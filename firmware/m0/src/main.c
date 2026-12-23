#include <zephyr/kernel.h>
#include <zephyr/drivers/uart.h>
#include <zephyr/sys/printk.h>
#include <zephyr/sys/reboot.h>
#include <hal/nrf_power.h>
#include <string.h>

static atomic_t return_to_loader;

static void receive(const struct device *usb, void *ctx)
{
    ARG_UNUSED(ctx);
    static const char request[] = "AR-M0-ENTER-UF2";
    static char line[sizeof(request)];
    static size_t used;
    uint8_t ch;

    if (!uart_irq_update(usb) || !uart_irq_rx_ready(usb)) {
        return;
    }
    while (uart_fifo_read(usb, &ch, 1) == 1) {
        if (ch == '\n') {
            if (used == sizeof(request)-1 && !memcmp(line, request, used)) {
                atomic_set(&return_to_loader, 1);
            }
            used = 0;
        } else if (used < sizeof(line)) {
            line[used++] = ch;
        }
    }
}

int main(void)
{
    const struct device *usb = DEVICE_DT_GET(DT_CHOSEN(zephyr_console));
    uint32_t seq = 0;
    int64_t next = 0;
    if (!device_is_ready(usb)) {
        return -1;
    }
    if (uart_irq_callback_user_data_set(usb, receive, NULL) != 0) {
        return -2;
    }
    uart_irq_rx_enable(usb);
    for (;;) {
        if (atomic_get(&return_to_loader)) {
            printk("AR M0 entering UF2\n");
            k_msleep(300);
            NRF_POWER->GPREGRET = 0x57;
            sys_reboot(SYS_REBOOT_COLD);
        }
        uint32_t dtr = 0;
        uart_line_ctrl_get(usb, UART_LINE_CTRL_DTR, &dtr);
        if (!dtr) {
            k_msleep(50);
            continue;
        }
        int64_t now = k_uptime_get();
        if (now >= next) {
            printk("AR M0.2 part=%x id=%08x%08x vtor=%08x seq=%u ms=%u\n",
                   NRF_FICR->INFO.PART, NRF_FICR->DEVICEID[1], NRF_FICR->DEVICEID[0],
                   SCB->VTOR, seq++, (uint32_t)now);
            next = now + 1000;
        }
        k_msleep(10);
    }
}
