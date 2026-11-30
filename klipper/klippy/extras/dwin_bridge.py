# DWIN T5UIC1 display bridge: passes the panel's MCU UART and the encoder
# through Klipper's API server. All drawing happens in an external client
# (dwinui, in host/), so klippy itself never renders anything.
#
# API endpoints:
#   dwin/send       {"data": base64}           queue bytes for the panel
#   dwin/subscribe  {"response_template": {}}  key and panel events
#   dwin/status     {}                         flow-control counters
#
# Copyright (C) 2026  Jasper M-W
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import base64
import logging

CHUNK = 48  # bytes per dwin_send, inside the 64-byte MCU message limit
MAX_QUEUE = 256 * 1024


class DwinBridge:
    def __init__(self, config):
        self.printer = config.get_printer()
        self.reactor = self.printer.get_reactor()
        self.mcu = self.printer.lookup_object('mcu')
        self.print_rate = config.getfloat('print_rate', 3000., minval=500.)
        self.queue = bytearray()
        self.credits = 0
        self.epoch = 0
        self.attached = False
        self.tokens = 0.
        self.last_refill = 0.
        self.counters = {'sent': 0, 'rx_overruns': 0, 'tx_overflows': 0}
        self.clients = {}
        self.cq = self.mcu.alloc_command_queue()
        self.send_cmd = self.reset_cmd = None
        self.mcu.register_config_callback(self._build_config)
        self.mcu.register_serial_response(
            self._bg_status, "dwin_status epoch=%c freed=%hu avail=%hu flags=%c")
        self.mcu.register_serial_response(self._bg_rx, "dwin_rx data=%*s")
        self.flush_timer = self.reactor.register_timer(self._flush)
        # Encoder: Marlin's E3V2 pins are EN1=PB15, EN2=PB12, ENC=PB14.
        buttons = self.printer.load_object(config, 'buttons')
        pins = [p.strip() for p in
                config.get('encoder_pins', '^PB15, ^PB12').split(',')]
        if len(pins) != 2:
            raise config.error("dwin_bridge: encoder_pins needs two pins")
        steps = config.getchoice('encoder_steps_per_detent', [2, 4], 4)
        buttons.register_rotary_encoder(
            pins[0], pins[1], lambda e: self._key('cw'),
            lambda e: self._key('ccw'), steps)
        buttons.register_buttons(
            [config.get('click_pin', '^!PB14')],
            lambda e, state: self._key('down' if state else 'up'))
        wh = self.printer.lookup_object('webhooks')
        wh.register_endpoint('dwin/send', self._handle_send)
        wh.register_endpoint('dwin/subscribe', self._handle_subscribe)
        wh.register_endpoint('dwin/status', self._handle_status)
        # After ready the boot screen holds until the client draws; after a
        # shutdown the MCU's own shutdown screen stays up.
        self.printer.register_event_handler('klippy:ready',
                                            lambda: self._attach(True))
        self.printer.register_event_handler('klippy:shutdown',
                                            lambda: self._attach(False))
        self.printer.register_event_handler('klippy:disconnect',
                                            self._detach)

    def _build_config(self):
        self.send_cmd = self.mcu.lookup_command("dwin_send data=%*s",
                                                cq=self.cq)
        self.reset_cmd = self.mcu.lookup_command(
            "dwin_reset epoch=%c boot=%c", cq=self.cq)
        self.tx_size = int(self.mcu.get_constant_float("DWIN_TX_SIZE"))

    # Flow control. The MCU returns credits as its TX ring drains; a reset
    # starts a new epoch so credits in flight from before it are ignored.
    def _attach(self, boot):
        if self.reset_cmd is None:
            return
        self.epoch = (self.epoch + 1) & 0xff
        self.queue = bytearray()
        self.credits = 0
        self.attached = False
        self.reset_cmd.send([self.epoch, 1 if boot else 0])
        self._emit({'event': 'reset'})

    def _detach(self):
        self.attached = False

    def _bg_status(self, params):
        self.reactor.register_async_callback(
            lambda e: self._on_status(params))

    def _on_status(self, params):
        if params['epoch'] != self.epoch:
            return
        flags = params['flags']
        if flags & 0x80:
            self.credits = params['avail']
            self.attached = True
        # Firmware before 2026-11-22 over-reports by a couple of bytes per
        # reset; the ring can never hold more than its size, so clamp.
        self.credits = min(self.credits + params['freed'], self.tx_size)
        if flags & 0x01:
            self.counters['rx_overruns'] += 1
        if flags & 0x02:
            self.counters['tx_overflows'] += 1
            logging.warning("dwin_bridge: MCU dropped data (credit bug)")
        if self.queue:
            self.reactor.update_timer(self.flush_timer, self.reactor.NOW)

    def _bg_rx(self, params):
        data = bytes(params['data'])
        self.reactor.register_async_callback(
            lambda e: self._emit({'event': 'rx',
                                  'data': base64.b64encode(data).decode()}))

    def _printing(self, eventtime):
        ps = self.printer.lookup_object('print_stats', None)
        return ps is not None and ps.get_status(eventtime)['state'] == 'printing'

    def _flush(self, eventtime):
        if not self.attached or not self.queue:
            return self.reactor.NEVER
        # While printing, cap the panel's share of the host link so step
        # queues are never starved by a thumbnail upload.
        limited = self._printing(eventtime)
        if limited:
            rate = self.print_rate
            self.tokens = min(rate * .1, self.tokens
                              + rate * (eventtime - self.last_refill))
        self.last_refill = eventtime
        while self.queue:
            n = min(CHUNK, len(self.queue), self.credits)
            if limited:
                n = min(n, int(self.tokens))
            if n <= 0:
                break
            self.send_cmd.send([self.queue[:n]])
            del self.queue[:n]
            self.credits -= n
            self.counters['sent'] += n
            if limited:
                self.tokens -= n
            break  # pace sends: 1 chunk per tick avoids MCU serial window overflow
        if not self.queue:
            return self.reactor.NEVER
        return eventtime + .01

    # API server
    def _emit(self, params):
        for cconn, template in list(self.clients.items()):
            if cconn.is_closed():
                del self.clients[cconn]
                continue
            msg = dict(template)
            msg['params'] = params
            cconn.send(msg)

    def _key(self, key):
        self._emit({'event': 'key', 'key': key})

    def _handle_send(self, web_request):
        data = base64.b64decode(web_request.get_str('data'))
        if len(self.queue) + len(data) > MAX_QUEUE:
            raise web_request.error("dwin_bridge: queue full")
        self.queue += data
        self.reactor.update_timer(self.flush_timer, self.reactor.NOW)
        web_request.send({'queued': len(self.queue)})

    def _handle_subscribe(self, web_request):
        cconn = web_request.get_client_connection()
        self.clients[cconn] = web_request.get_dict('response_template', {})
        web_request.send({'attached': self.attached})

    def stats(self, eventtime):
        # Called by extras/statistics for the periodic "Stats" log line.
        return False, 'dwin: sent=%d queued=%d credits=%d rx_overruns=%d tx_overflows=%d' % (
            self.counters['sent'], len(self.queue), self.credits,
            self.counters['rx_overruns'], self.counters['tx_overflows'])

    def _handle_status(self, web_request):
        web_request.send(dict(self.counters, queued=len(self.queue),
                              credits=self.credits, epoch=self.epoch,
                              attached=self.attached))


def load_config(config):
    return DwinBridge(config)
