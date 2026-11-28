/* Core Linux interface */
irqreturn_t nvidia_isr(int irq, void *arg) { return IRQ_HANDLED; }
long nvidia_ioctl(struct file *file, unsigned int cmd, unsigned long arg) {
    return NV_ESC_RM_ALLOC;
}
