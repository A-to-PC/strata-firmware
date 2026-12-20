@ Strata patch for FlashForge's Creator 5 mainboard firmware (control 1.3.3,
@ FlashForge 2.0.2), X/Y control update FUN_08000c30.
@
@ Stock computes "time since the last step" at the top of the update
@ (0x08000c52) but reads the step phase and period much later (0x08000e12..
@ 0x08000e1a). A step interrupt in between leaves the interpolation half on
@ the old step and half on the new one, about a whole step ahead for one
@ update; at 40.4 mm rotation distance and 16 microsteps that repeats every
@ 101 control periods, a 198 Hz tone.
@
@ Replaces 0x08000e04..0x08000e1d: reads the step period, phase, increment
@ and direction together with interrupts masked (a few instructions). If
@ the last step is still the one stock measured from at the sample
@ (sample time - last step == stock's elapsed at +0x7c), everything is
@ passed on exactly as stock had it, whatever the idle time. If a step has
@ landed since, the time since the step is 0: the motor is on the new step.
@ Everything after it is stock.
        .syntax unified
        .thumb
        .section .text.cave, "ax"
        .global strata_cave
        .thumb_func
strata_cave:
        ldrb.w  r2, [r4, #114]          @ interpolation on? (stock 0x08000e04)
        cmp     r2, #0
        beq.w   ret_skip                @ stock: cbz r2, 0x08000e7a
        mrs     ip, PRIMASK             @ keep the caller's mask (r12 is free here)
        cpsid   i
        ldr     r0, [r4, #128]          @ last_period (stock: r0, read at 0x08000dda)
        ldr     r1, [r4, #124]          @ elapsed at the sample (stock: r1, 0x08000dea)
        ldr     r2, [r4, #120]          @ this sample's timer value
        ldr     r3, [r4, #116]          @ last_step, as it is now
        subs    r2, r2, r3
        cmp     r2, r1                  @ still the step the sample measured from?
        it      ne
        movne   r1, #0                  @ no: a step landed since, the motor is on it
        ldrh.w  r2, [r4, #106]          @ phase increment
        ldrb.w  r6, [r4, #92]           @ direction
        ldrh.w  r3, [r4, #104]          @ phase
        msr     PRIMASK, ip
        vmov    s0, r1
        vmov    s2, r0
        b.w     ret_main                @ stock continues at 0x08000e1e
