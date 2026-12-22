from concurrent.futures import ProcessPoolExecutor
import math
import os
import random
import shutil
import signal
import sys
import time

HIDE_CURSOR = "\033[?25l"
SHOW_CURSOR = "\033[?25h"
CLEAR_HOME = "\033[2J\033[H"
MOVE_HOME = "\033[H"
RESET = "\033[0m"

# Standard 2x4 Braille dot bit layout:
# (0,0)=0x01 (0,1)=0x08
# (1,0)=0x02 (1,1)=0x10
# (2,0)=0x04 (2,1)=0x20
# (3,0)=0x40 (3,1)=0x80
BRAILLE_BITS = {
    (0, 0): 0x01,
    (1, 0): 0x02,
    (2, 0): 0x04,
    (0, 1): 0x08,
    (1, 1): 0x10,
    (2, 1): 0x20,
    (3, 0): 0x40,
    (3, 1): 0x80,
}

# Blender-inspired vibrant palette per generation
GEN_PALETTE = [
    (255, 94, 126),   # Gen 0: Coral Rose
    (255, 179, 71),   # Gen 1: Warm Amber
    (250, 232, 90),   # Gen 2: Electric Lemon
    (86, 227, 159),   # Gen 3: Mint Emerald
    (64, 201, 255),   # Gen 4: Cyan Sky
    (138, 130, 255),  # Gen 5: Iris Violet
    (232, 114, 255),  # Gen 6: Neon Orchid
    (255, 138, 212),  # Gen 7: Bubblegum Pink
    (140, 255, 218),  # Gen 8: Aqua Glow
]

CIRCLE_COLOR = "\033[38;2;210;218;235m"
BLADE_COLOR = "\033[38;2;255;255;255m"

running = True


def handle_sigint(signum, frame):
    global running
    running = False


def gen_ansi(gen):
    r, g, b = GEN_PALETTE[gen % len(GEN_PALETTE)]
    return f"\033[38;2;{r};{g};{b}m"


class Ball:
    __slots__ = ("x", "y", "vx", "vy", "radius", "gen", "cooldown")

    def __init__(self, x, y, vx, vy, radius, gen=0):
        self.x = x
        self.y = y
        self.vx = vx
        self.vy = vy
        self.radius = radius
        self.gen = gen
        self.cooldown = 0.0


def angle_diff(a, b):
    """Smallest signed angle difference (a - b) normalized to [-pi, pi]."""
    return (a - b + math.pi) % (2.0 * math.pi) - math.pi


def set_subpixel(bits_grid, color_grid, px, py, width_px, height_px, color_code=None):
    if 0 <= px < width_px and 0 <= py < height_px:
        cell_x = px // 2
        cell_y = py // 4
        bits_grid[cell_y][cell_x] |= BRAILLE_BITS[(py % 4, px % 2)]
        if color_code is not None:
            color_grid[cell_y][cell_x] = color_code


def draw_line(bits_grid, color_grid, x0, y0, x1, y1, width_px, height_px, color_code=None):
    steps = int(max(abs(x1 - x0), abs(y1 - y0)) * 2) + 1
    for i in range(steps + 1):
        t = i / steps
        px = int(round(x0 + (x1 - x0) * t))
        py = int(round(y0 + (y1 - y0) * t))
        set_subpixel(bits_grid, color_grid, px, py, width_px, height_px, color_code)


def draw_circle_outline(bits_grid, color_grid, cx, cy, r, width_px, height_px, color_code=None):
    circumference_steps = max(140, int(2 * math.pi * r * 2))
    for i in range(circumference_steps):
        theta = (2.0 * math.pi * i) / circumference_steps
        px = int(round(cx + r * math.cos(theta)))
        py = int(round(cy + r * math.sin(theta)))
        set_subpixel(bits_grid, color_grid, px, py, width_px, height_px, color_code)


def draw_filled_disc(bits_grid, color_grid, cx, cy, r, width_px, height_px, color_code):
    min_x = max(0, int(math.floor(cx - r)))
    max_x = min(width_px - 1, int(math.ceil(cx + r)))
    min_y = max(0, int(math.floor(cy - r)))
    max_y = min(height_px - 1, int(math.ceil(cy + r)))
    r_sq = r * r
    for py in range(min_y, max_y + 1):
        dy = py - cy
        dy_sq = dy * dy
        for px in range(min_x, max_x + 1):
            dx = px - cx
            if dx * dx + dy_sq <= r_sq:
                cell_x = px >> 1
                cell_y = py >> 2
                bits_grid[cell_y][cell_x] |= BRAILLE_BITS[(py & 3, px & 1)]
                color_grid[cell_y][cell_x] = color_code


def update_ball_motion(ball, pcx, pcy, pr, dt):
    """Move ball across the full interior and bounce inward with slight scatter."""
    turn = random.uniform(-2.2, 2.2) * dt
    cos_t = math.cos(turn)
    sin_t = math.sin(turn)
    nvx = ball.vx * cos_t - ball.vy * sin_t
    nvy = ball.vx * sin_t + ball.vy * cos_t

    speed = math.hypot(nvx, nvy)
    target_speed = 26.0
    if speed > 1e-6:
        speed = speed + (target_speed - speed) * min(1.0, 3.0 * dt)
        ball.vx = (nvx / speed) * speed
        ball.vy = (nvy / speed) * speed
    else:
        ang = random.uniform(0, 2.0 * math.pi)
        ball.vx = math.cos(ang) * target_speed
        ball.vy = math.sin(ang) * target_speed

    ball.x += ball.vx * dt
    ball.y += ball.vy * dt

    max_dist = max(0.0, pr - ball.radius)
    dx = ball.x - pcx
    dy = ball.y - pcy
    dist = math.hypot(dx, dy)

    if dist > max_dist and dist > 1e-6:
        nx = dx / dist
        ny = dy / dist
        ball.x = pcx + nx * max_dist
        ball.y = pcy + ny * max_dist

        vn = ball.vx * nx + ball.vy * ny
        if vn > 0:
            ball.vx -= 2.0 * vn * nx
            ball.vy -= 2.0 * vn * ny

        scatter = random.uniform(-0.35, 0.35)
        sc = math.cos(scatter)
        ss = math.sin(scatter)
        rvx, rvy = ball.vx, ball.vy
        ball.vx = rvx * sc - rvy * ss
        ball.vy = rvx * ss + rvy * sc


def separate_balls_fast(balls, pcx, pcy, pr, cell_size):
    """Fast spatial-bucket collision pass in main process with zero IPC overhead."""
    n = len(balls)
    if n < 2:
        return

    buckets = {}
    inv_cell = 1.0 / cell_size
    for idx, b in enumerate(balls):
        key = (int(math.floor(b.x * inv_cell)), int(math.floor(b.y * inv_cell)))
        bucket = buckets.get(key)
        if bucket is None:
            buckets[key] = [idx]
        else:
            bucket.append(idx)

    neighbors = (
        (-1, -1), (0, -1), (1, -1),
        (-1, 0),  (0, 0),  (1, 0),
        (-1, 1),  (0, 1),  (1, 1),
    )

    for (gx, gy), indices in buckets.items():
        for i in indices:
            a = balls[i]
            ax, ay, ar = a.x, a.y, a.radius
            for ox, oy in neighbors:
                adj = buckets.get((gx + ox, gy + oy))
                if adj is None:
                    continue
                for j in adj:
                    if j <= i:
                        continue
                    b = balls[j]
                    dx = b.x - ax
                    dy = b.y - ay
                    min_dist = ar + b.radius
                    dist_sq = dx * dx + dy * dy
                    if 1e-6 < dist_sq < min_dist * min_dist:
                        dist = math.sqrt(dist_sq)
                        overlap = (min_dist - dist) * 0.5
                        nx = dx / dist
                        ny = dy / dist
                        ax -= nx * overlap
                        ay -= ny * overlap
                        b.x += nx * overlap
                        b.y += ny * overlap

                        rvx = b.vx - a.vx
                        rvy = b.vy - a.vy
                        vel_along_normal = rvx * nx + rvy * ny
                        if vel_along_normal < 0:
                            impulse = -0.85 * vel_along_normal
                            a.vx -= impulse * nx
                            a.vy -= impulse * ny
                            b.vx += impulse * nx
                            b.vy += impulse * ny
            a.x, a.y = ax, ay

    for b in balls:
        max_dist = max(0.0, pr - b.radius)
        dx = b.x - pcx
        dy = b.y - pcy
        dist = math.hypot(dx, dy)
        if dist > max_dist and dist > 1e-6:
            b.x = pcx + (dx / dist) * max_dist
            b.y = pcy + (dy / dist) * max_dist


def split_ball(ball, blade_angle, min_radius):
    """Split one ball into two smaller balls of the next generation."""
    next_radius = max(min_radius, ball.radius * 0.85)
    offset = max(0.9, next_radius * 0.7)

    perp_x = -math.sin(blade_angle)
    perp_y = math.cos(blade_angle)

    speed = 26.0
    next_gen = ball.gen + 1

    b1 = Ball(
        ball.x + perp_x * offset,
        ball.y + perp_y * offset,
        perp_x * speed + random.uniform(-10, 10),
        perp_y * speed + random.uniform(-10, 10),
        next_radius,
        gen=next_gen,
    )
    b2 = Ball(
        ball.x - perp_x * offset,
        ball.y - perp_y * offset,
        -perp_x * speed + random.uniform(-10, 10),
        -perp_y * speed + random.uniform(-10, 10),
        next_radius,
        gen=next_gen,
    )
    b1.cooldown = 0.20
    b2.cooldown = 0.20
    return [b1, b2]


def build_interior_samples(pcx, pcy, pr, step=3.0):
    """Precompute subpixel sample points inside the circle to measure zero-space fill."""
    pts = []
    min_x = int(math.floor(pcx - pr))
    max_x = int(math.ceil(pcx + pr))
    min_y = int(math.floor(pcy - pr))
    max_y = int(math.ceil(pcy + pr))
    inner_r_sq = (pr - 0.6) ** 2

    y = float(min_y)
    while y <= max_y:
        x = float(min_x)
        while x <= max_x:
            dx = x - pcx
            dy = y - pcy
            if dx * dx + dy * dy <= inner_r_sq:
                pts.append((x, y))
            x += step
        y += step
    return pts


def _mp_count_covered(args):
    """Multiprocess worker: count covered interior sample points on a separate core."""
    sample_chunk, ball_circles = args
    covered = 0
    for sx, sy in sample_chunk:
        for bx, by, r_sq in ball_circles:
            dx = sx - bx
            dy = sy - by
            if dx * dx + dy * dy <= r_sq:
                covered += 1
                break
    return covered


def _mp_render_rows(args):
    """Multiprocess worker: encode a row slice into ANSI + Braille strings on a separate core."""
    row_indices, bits_slice, color_slice, draw_cols = args
    out = []
    for offset_idx, r_idx in enumerate(row_indices):
        row_bits = bits_slice[offset_idx]
        row_cols = color_slice[offset_idx]
        parts = []
        active_color = None
        for c_idx in range(draw_cols):
            code = row_bits[c_idx]
            ch = chr(0x2800 + code)
            col = row_cols[c_idx] if code else None
            if col != active_color:
                if active_color is not None:
                    parts.append(RESET)
                if col is not None:
                    parts.append(col)
                active_color = col
            parts.append(ch)
        if active_color is not None:
            parts.append(RESET)
        out.append((r_idx, "".join(parts)))
    return out


def chunk_list(seq, n_chunks):
    if not seq:
        return []
    n_chunks = max(1, min(n_chunks, len(seq)))
    size = math.ceil(len(seq) / n_chunks)
    return [seq[i : i + size] for i in range(0, len(seq), size)]


def main():
    signal.signal(signal.SIGINT, handle_sigint)
    sys.stdout.write(HIDE_CURSOR + CLEAR_HOME)
    sys.stdout.flush()

    workers = os.cpu_count() or 8
    hard_max_balls = 1500
    fill_stop_threshold = 0.97
    angular_speed = 3.2
    target_dt = 0.016  # Uncapped fast pacing (~60 FPS target)

    pool = ProcessPoolExecutor(max_workers=workers)

    try:
        cols, rows = shutil.get_terminal_size(fallback=(100, 32))
        draw_rows = max(12, rows - 2)
        draw_cols = max(24, cols)

        width_px = draw_cols * 2
        height_px = draw_rows * 4

        pcx = width_px / 2.0
        pcy = height_px / 2.0
        pr = min(width_px * 0.43, height_px * 0.45)

        min_radius = 1.6
        initial_radius = max(4.2, pr * 0.13)
        sample_pts = build_interior_samples(pcx, pcy, pr, step=2.0)
        sample_chunks = chunk_list(sample_pts, workers * 2)

        balls = [
            Ball(
                pcx,
                pcy,
                28.0,
                16.0,
                initial_radius,
                gen=0,
            )
        ]

        blade_angle = 0.0
        blade_active = True
        fill_pct = 0.0
        status = "SLICING (Ctrl+C to quit)"
        last_time = time.monotonic()

        while running:
            now = time.monotonic()
            dt = min(0.05, max(0.004, now - last_time))
            last_time = now

            new_cols, new_rows = shutil.get_terminal_size(fallback=(cols, rows))
            if (new_cols, new_rows) != (cols, rows):
                cols, rows = new_cols, new_rows
                draw_rows = max(12, rows - 2)
                draw_cols = max(24, cols)
                width_px = draw_cols * 2
                height_px = draw_rows * 4
                pcx = width_px / 2.0
                pcy = height_px / 2.0
                pr = min(width_px * 0.43, height_px * 0.45)
                sample_pts = build_interior_samples(pcx, pcy, pr, step=3.0)
                sample_chunks = chunk_list(sample_pts, workers * 2)

            prev_angle = blade_angle
            if blade_active:
                blade_angle = (blade_angle + angular_speed * dt) % (2.0 * math.pi)

            next_balls = []
            for b in balls:
                update_ball_motion(b, pcx, pcy, pr, dt)
                b.cooldown = max(0.0, b.cooldown - dt)

                if blade_active and b.cooldown <= 0.0 and len(next_balls) + 2 <= hard_max_balls:
                    ball_theta = math.atan2(b.y - pcy, b.x - pcx) % (2.0 * math.pi)
                    diff_prev = angle_diff(ball_theta, prev_angle)
                    diff_curr = angle_diff(ball_theta, blade_angle)
                    crossed = (
                        (diff_prev >= 0 and diff_curr <= 0 and abs(diff_prev - diff_curr) < math.pi)
                        or (diff_prev <= 0 and diff_curr >= 0 and abs(diff_prev - diff_curr) < math.pi)
                    )
                    if crossed:
                        next_balls.extend(split_ball(b, blade_angle, min_radius))
                        continue

                next_balls.append(b)
            balls = next_balls

            cell_size = max(4.0, initial_radius * 2.0)
            for _ in range(2):
                separate_balls_fast(balls, pcx, pcy, pr, cell_size)

            # Submit multiprocess tasks across all cores without GIL contention
            ball_circles = [(b.x, b.y, b.radius * b.radius) for b in balls]
            cov_fut = None
            if sample_pts and ball_circles:
                cov_fut = pool.map(
                    _mp_count_covered,
                    [(sc, ball_circles) for sc in sample_chunks],
                    chunksize=1,
                )

            bits_grid = [[0 for _ in range(draw_cols)] for _ in range(draw_rows)]
            color_grid = [[None for _ in range(draw_cols)] for _ in range(draw_rows)]

            for b in balls:
                draw_filled_disc(
                    bits_grid,
                    color_grid,
                    b.x,
                    b.y,
                    b.radius,
                    width_px,
                    height_px,
                    gen_ansi(b.gen),
                )

            draw_circle_outline(
                bits_grid,
                color_grid,
                pcx,
                pcy,
                pr,
                width_px,
                height_px,
                CIRCLE_COLOR,
            )

            tip_x = pcx + pr * math.cos(blade_angle)
            tip_y = pcy + pr * math.sin(blade_angle)
            draw_line(
                bits_grid,
                color_grid,
                pcx,
                pcy,
                tip_x,
                tip_y,
                width_px,
                height_px,
                BLADE_COLOR,
            )

            row_indices = list(range(draw_rows))
            row_chunks = chunk_list(row_indices, workers * 2)
            render_tasks = [
                (rc, [bits_grid[i] for i in rc], [color_grid[i] for i in rc], draw_cols)
                for rc in row_chunks
            ]
            render_iter = pool.map(_mp_render_rows, render_tasks, chunksize=1)

            if cov_fut is not None:
                covered = sum(cov_fut)
                fill_ratio = covered / len(sample_pts)
            else:
                fill_ratio = 0.0 if not balls else 1.0

            fill_pct = fill_ratio * 100.0
            if blade_active and (fill_ratio >= fill_stop_threshold or len(balls) >= hard_max_balls):
                blade_active = False
                status = "ZERO SPACE LEFT — BLADE STOPPED (Ctrl+C to quit)"

            rendered_map = {}
            for chunk_res in render_iter:
                for r_idx, line_str in chunk_res:
                    rendered_map[r_idx] = line_str
            rendered_lines = [rendered_map[i] for i in range(draw_rows)]

            max_gen = max((b.gen for b in balls), default=0)
            deg = int(math.degrees(blade_angle)) % 360
            hud = (
                f" Cores: {workers} | Balls: {len(balls)}/{hard_max_balls} | "
                f"Fill: {fill_pct:5.1f}% | Gen: {max_gen} | Blade: {deg:3d}° | {status}"
            )
            hud = hud[:draw_cols].ljust(draw_cols)

            sys.stdout.write(MOVE_HOME + "\n".join(rendered_lines) + "\n" + hud)
            sys.stdout.flush()

            elapsed = time.monotonic() - now
            if elapsed < target_dt:
                time.sleep(max(0.0, (target_dt - elapsed) * 0.25))

    except KeyboardInterrupt:
        pass
    finally:
        pool.shutdown(wait=False, cancel_futures=True)
        sys.stdout.write(RESET + SHOW_CURSOR + "\n")
        sys.stdout.flush()


if __name__ == "__main__":
    main()
