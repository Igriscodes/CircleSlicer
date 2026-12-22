# Circle Slicer

This is a **terminal-based physics/splitting simulation** written in Python that renders high-resolution 24-bit color graphics in your console using **Unicode Braille characters** (`U+2800`–`U+28FF`) and **multiprocessing**.

### What It Simulates

* **The setup:** A circular arena with a rotating radius "blade" sweeping from the center to the edge.


* **The mechanics:** Bouncing balls move inside the circle, collide with the boundary and each other (via spatial-bucket partitioning), and **split into two smaller balls** of the next generation whenever the blade crosses their angle relative to the center (subject to a short cooldown and a `1500`-ball cap).


* **Color & HUD:** Each generation gets a distinct RGB color from a 9-color palette, and the bottom status bar tracks CPU cores, ball count, estimated interior fill percentage, max generation, blade angle, and stop state (`97%` fill or `1500` balls).



### How It Renders

* **Subpixel Braille canvas:** Each terminal cell represents a `2×4` pixel block (`BRAILLE_BITS`), turning text terminals into a surprisingly crisp canvas.


* **Multiprocessing (`ProcessPoolExecutor`):** Offloads two heavy per-frame jobs across CPU cores—counting how many interior sample points are covered by discs (`_mp_count_covered`) and encoding rows into ANSI + Braille strings (`_mp_render_rows`).
