# Header words stored after START block 1 (the "late" knob): every one saves
# three cycles, if it still gets there before the engine reads it. x = p1, the
# only delay that has to give way to the extra stores. late=3 puts word 7 at
# nine cycles after START, past its deadline of about eight: it must fail.
base(p1=4, d2=16, p2=40, pl1=10, d3=14, p3=27, pl2=10, lpos=2, wgap=1, late=0, iram=1)
add("prod")
for late, tries in ((1, (3, 4)), (2, (0, 1, 2)), (3, (1,))):
    for p1 in tries:
        add("late%d" % late, p1, late=late, p1=p1)
# Fits in IRAM with [env:NM-CYD]'s flags and -D SHA_BENCH=2, but not many more do.
