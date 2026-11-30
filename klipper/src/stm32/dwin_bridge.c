// DWIN T5UIC1 display bridge on USART2 (PA2 TX / PA3 RX on Ender 3 S1)
// or USART3 (PB10 TX / PB11 RX on Ender 3 V2).
//
// The host owns all drawing; this file only moves bytes, with credit-based
// flow control so the host can never overrun the 115200 baud panel link.
// It also draws two fixed screens on its own: a boot screen while no host
// is attached, and a shutdown screen when the MCU enters shutdown.
//
// Copyright (C) 2026  Jasper M-W
//
// This file may be distributed under the terms of the GNU GPLv3 license.

#include "autoconf.h" // CONFIG_DWIN_BRIDGE_BAUD
#include "board/armcm_boot.h" // armcm_enable_irq
#include "board/irq.h" // irq_disable
#include "board/misc.h" // timer_read_time
#include "command.h" // DECL_COMMAND
#include "compiler.h" // barrier
#include "internal.h" // enable_pclock
#include "sched.h" // DECL_TASK
#include "dwin_fallback.h" // dwin_screen_boot

#if CONFIG_MACH_STM32F4
DECL_CONSTANT_STR("RESERVE_PINS_dwin", "PA3,PA2");
#define DW_USART USART2
#define DW_IRQn  USART2_IRQn
#define DW_RX_PIN GPIO('A', 3)
#define DW_TX_PIN GPIO('A', 2)
#define DW_AF    7
#else
DECL_CONSTANT_STR("RESERVE_PINS_dwin", "PB11,PB10");
#define DW_USART USART3
#define DW_IRQn  USART3_IRQn
#define DW_RX_PIN GPIO('B', 11)
#define DW_TX_PIN GPIO('B', 10)
#define DW_AF    7
#endif

#define TX_SIZE 512 // power of two, so free-running uint16 indexes wrap cleanly
#define RX_SIZE 64
#define RX_CHUNK 40 // keeps dwin_rx under MESSAGE_MAX
#define REPORT_AT 96 // batch credit returns
#define BOOT_DELAY_US 1500000 // panel needs ~1 s after power-on before it listens

DECL_CONSTANT("DWIN_TX_SIZE", TX_SIZE);

enum {
    DF_RX_OVERRUN = 1 << 0,
    DF_TX_OVERFLOW = 1 << 1,
    DF_RESET_REPLY = 1 << 7,
};

#define CR1_FLAGS (USART_CR1_UE | USART_CR1_RE | USART_CR1_TE | USART_CR1_RXNEIE)

static const uint8_t frame_tail[4] = { 0xCC, 0x33, 0xC3, 0x3C };

static uint8_t tx_buf[TX_SIZE], rx_buf[RX_SIZE];
static volatile uint16_t tx_head, tx_tail, rx_head, rx_tail, tx_freed;
static uint8_t epoch, flags, host_active, boot_state;
static uint32_t boot_deadline;
static struct task_wake dwin_wake;

void
dwin_usart_irq(void)
{
    uint32_t sr = DW_USART->SR;
    if (sr & (USART_SR_RXNE | USART_SR_ORE)) {
        uint8_t data = DW_USART->DR;
        uint16_t h = rx_head;
        if ((uint16_t)(h - rx_tail) >= RX_SIZE) {
            flags |= DF_RX_OVERRUN;
        } else {
            rx_buf[h % RX_SIZE] = data;
            rx_head = h + 1;
        }
        sched_wake_task(&dwin_wake);
    }
    if (sr & USART_SR_TXE && DW_USART->CR1 & USART_CR1_TXEIE) {
        uint16_t t = tx_tail;
        if (t == tx_head) {
            DW_USART->CR1 = CR1_FLAGS;
        } else {
            DW_USART->DR = tx_buf[t % TX_SIZE];
            tx_tail = t + 1;
            tx_freed++;
        }
        sched_wake_task(&dwin_wake);
    }
}

static uint_fast16_t
tx_space(void)
{
    return TX_SIZE - (uint16_t)(tx_head - tx_tail);
}

static int
tx_push(const uint8_t *data, uint_fast16_t len)
{
    if (len > tx_space())
        return -1;
    uint16_t h = tx_head;
    for (uint_fast16_t i = 0; i < len; i++)
        tx_buf[(uint16_t)(h + i) % TX_SIZE] = data[i];
    barrier();
    tx_head = h + len;
    DW_USART->CR1 = CR1_FLAGS | USART_CR1_TXEIE;
    return 0;
}

// Drop unsent bytes and terminate whatever packet they may have cut short.
static void
tx_restart(void)
{
    irqstatus_t f = irq_save();
    tx_tail = tx_head;
    tx_freed = 0;
    irq_restore(f);
    tx_push(frame_tail, sizeof(frame_tail));
}

void
dwin_init(void)
{
    enable_pclock((uint32_t)DW_USART);
    uint32_t pclk = get_pclock_frequency((uint32_t)DW_USART);
    uint32_t div = DIV_ROUND_CLOSEST(pclk, CONFIG_DWIN_BRIDGE_BAUD);
    DW_USART->BRR = (((div / 16) << USART_BRR_DIV_Mantissa_Pos)
                   | ((div % 16) << USART_BRR_DIV_Fraction_Pos));
    DW_USART->CR1 = CR1_FLAGS;
    armcm_enable_irq(dwin_usart_irq, DW_IRQn, 3);
    gpio_peripheral(DW_RX_PIN, GPIO_FUNCTION(DW_AF), 1);
    gpio_peripheral(DW_TX_PIN, GPIO_FUNCTION(DW_AF), 0);
}
DECL_INIT(dwin_init);

void
command_dwin_send(uint32_t *args)
{
    uint8_t len = args[0];
    uint8_t *data = command_decode_ptr(args[1]);
    host_active = 1;
    if (tx_push(data, len))
        flags |= DF_TX_OVERFLOW;
}
DECL_COMMAND_FLAGS(command_dwin_send, HF_IN_SHUTDOWN, "dwin_send data=%*s");

// Start a new credit epoch. The reply's avail field is the host's new credit.
void
command_dwin_reset(uint32_t *args)
{
    epoch = args[0];
    host_active = 1;
    tx_restart();
    if (args[1])
        tx_push(dwin_screen_boot, sizeof(dwin_screen_boot));
    // The IRQ may already have sent a few bytes; avail covers them, so
    // they must not be reported again as freed.
    irqstatus_t irq = irq_save();
    uint16_t avail = tx_space();
    tx_freed = 0;
    irq_restore(irq);
    uint8_t f = flags | DF_RESET_REPLY;
    flags = 0;
    sendf("dwin_status epoch=%c freed=%hu avail=%hu flags=%c"
          , epoch, 0, avail, f);
}
DECL_COMMAND_FLAGS(command_dwin_reset, HF_IN_SHUTDOWN
                   , "dwin_reset epoch=%c boot=%c");

void
dwin_task(void)
{
    if (!host_active && boot_state < 2) {
        uint32_t now = timer_read_time();
        if (!boot_state) {
            boot_deadline = now + timer_from_us(BOOT_DELAY_US);
            boot_state = 1;
        } else if (!timer_is_before(now, boot_deadline)) {
            tx_restart();
            tx_push(dwin_screen_boot, sizeof(dwin_screen_boot));
            boot_state = 2;
        }
    }
    if (!sched_check_wake(&dwin_wake))
        return;

    uint16_t h = rx_head, t = rx_tail;
    if (h != t) {
        uint8_t buf[RX_CHUNK];
        uint_fast8_t n = 0;
        while (t != h && n < RX_CHUNK)
            buf[n++] = rx_buf[t++ % RX_SIZE];
        rx_tail = t;
        sendf("dwin_rx data=%*s", n, buf);
        if (t != h)
            sched_wake_task(&dwin_wake);
    }

    if (!host_active)
        return;
    irqstatus_t f = irq_save();
    uint16_t freed = tx_freed;
    int report = freed >= REPORT_AT || (freed && tx_head == tx_tail);
    if (report)
        tx_freed = 0;
    irq_restore(f);
    if (report || flags) {
        uint8_t fl = flags;
        flags = 0;
        sendf("dwin_status epoch=%c freed=%hu avail=%hu flags=%c"
              , epoch, report ? freed : 0, 0, fl);
    }
}
DECL_TASK(dwin_task);

// Runs with irqs off; the screen goes out once the shutdown path re-enables them.
void
dwin_shutdown(void)
{
    tx_restart();
    tx_push(dwin_screen_shutdown, sizeof(dwin_screen_shutdown));
}
DECL_SHUTDOWN(dwin_shutdown);
