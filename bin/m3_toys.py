"""Physics core for m3-ball: soft balls, rigid bodies, liquid, snow, multi-monitor arena.

Pure Python, no dependencies. Everything lives in global (layout) coordinates so
things can roll from one monitor onto the next.
"""
import math, random

try:
    import numpy as np
except ImportError:      # the pure-Python fluid below is used instead
    np = None


# ------------------------------------------------------------------ arena ---

class Arena:
    """Free space = union of rectangles (one per monitor, minus the bar)."""

    WALL_R = 7.0     # collision half-thickness of a drawn wall (thick enough not to tunnel)

    def __init__(self, rects):
        self.rects = [tuple(map(float, r)) for r in rects]
        self.walls = []   # drawn segments (x0, y0, x1, y1)
        self.solids = []  # solid rectangles (x0, y0, x1, y1), e.g. floating windows
        self.pegs = []    # static circles (x, y, r): pegs and planets
        self._grid = {}
        self.MAX_PEGS = 160

    def _regrid(self):
        self._grid = {}
        for pg in self.pegs:
            self._grid.setdefault((int(pg[0] // 64), int(pg[1] // 64)), []).append(pg)

    def add_peg(self, x, y, r=11.0):
        self.pegs.append((float(x), float(y), float(r)))
        del self.pegs[:max(0, len(self.pegs) - self.MAX_PEGS)]
        self._regrid()

    def remove_peg_near(self, x, y, slack=12.0):
        """Remove the peg under (x, y). Returns the removed peg or None."""
        for pg in reversed(self.pegs):
            if math.hypot(x - pg[0], y - pg[1]) <= pg[2] + slack:
                self.pegs.remove(pg)
                self._regrid()
                return pg
        return None

    def peg_hit(self, x, y, rad):
        if not self.pegs:
            return None
        cx, cy = int(x // 64), int(y // 64)
        for gx in (cx - 1, cx, cx + 1):
            for gy in (cy - 1, cy, cy + 1):
                for px, py, pr in self._grid.get((gx, gy), ()):
                    dx, dy = x - px, y - py
                    reach = pr + rad
                    d2 = dx * dx + dy * dy
                    if d2 < reach * reach:
                        d = math.sqrt(d2)
                        if d < 1e-6:
                            return px, py - reach, 0.0, -1.0
                        return px + dx / d * reach, py + dy / d * reach, dx / d, dy / d
        return None

    def solid_hit(self, x, y, rad):
        for l, t, r, b in self.solids:
            if l - rad < x < r + rad and t - rad < y < b + rad:
                dl, dr = x - (l - rad), (r + rad) - x
                du, dd = y - (t - rad), (b + rad) - y
                # biased toward the top face so things deep inside a window are lifted out, not dropped through
                m = min(dl, dr, du * 0.45, dd * 1.8)
                if m == du * 0.45:
                    return x, t - rad, 0.0, -1.0
                if m == dd * 1.8:
                    return x, b + rad, 0.0, 1.0
                if m == dl:
                    return l - rad, y, -1.0, 0.0
                return r + rad, y, 1.0, 0.0
        return None

    def wall_hit(self, x, y, rad):
        reach = rad + self.WALL_R
        for x0, y0, x1, y1 in self.walls:
            dx, dy = x1 - x0, y1 - y0
            L2 = dx * dx + dy * dy
            t = 0.0 if L2 == 0 else max(0.0, min(1.0, ((x - x0) * dx + (y - y0) * dy) / L2))
            cx, cy = x0 + t * dx, y0 + t * dy
            ox, oy = x - cx, y - cy
            d2 = ox * ox + oy * oy
            if d2 < reach * reach:
                d = math.sqrt(d2)
                if d < 1e-6:        # dead centre: push perpendicular to the wall
                    ln = math.sqrt(L2) or 1.0
                    ux, uy = -dy / ln, dx / ln
                else:
                    ux, uy = ox / d, oy / d
                return cx + ux * reach, cy + uy * reach, ux, uy
        return None

    def wall_near(self, x, y, dist=14.0):
        for i, (x0, y0, x1, y1) in enumerate(self.walls):
            dx, dy = x1 - x0, y1 - y0
            L2 = dx * dx + dy * dy
            t = 0.0 if L2 == 0 else max(0.0, min(1.0, ((x - x0) * dx + (y - y0) * dy) / L2))
            if math.hypot(x - (x0 + t * dx), y - (y0 + t * dy)) < dist:
                return i
        return None

    def inside(self, x, y):
        for l, t, r, b in self.rects:
            if l <= x <= r and t <= y <= b:
                return True
        return False

    def push(self, x, y, rad):
        """None if a circle of radius rad fits at (x,y), else (qx, qy, nx, ny):
        the nearest legal spot and the surface normal pointing into free space."""
        if self.walls:
            w = self.wall_hit(x, y, rad)
            if w:
                return w
        if self.solids:
            w = self.solid_hit(x, y, rad)
            if w:
                return w
        if self.pegs:
            w = self.peg_hit(x, y, rad)
            if w:
                return w
        for l, t, r, b in self.rects:
            if l + rad <= x <= r - rad and t + rad <= y <= b - rad:
                return None
        ins = self.inside
        if ins(x - rad, y) and ins(x + rad, y) and ins(x, y - rad) and ins(x, y + rad):
            return None      # straddling the seam between two monitors
        best, bd = None, 1e30
        for l, t, r, b in self.rects:
            if r - l < 2 * rad or b - t < 2 * rad:
                continue
            qx = min(max(x, l + rad), r - rad)
            qy = min(max(y, t + rad), b - rad)
            d = (qx - x) ** 2 + (qy - y) ** 2
            if d < bd:
                bd, best = d, (qx, qy)
        if best is None:
            return None
        d = math.sqrt(bd) or 1.0
        return best[0], best[1], (best[0] - x) / d, (best[1] - y) / d

    def push_np(self, pos, rad):
        """Vectorised push(): moves penetrating points in `pos` (N,2) out of walls and off the
        edge of the screen space. Returns (hit mask, normals (N,2))."""
        n = len(pos)
        hit = np.zeros(n, bool)
        nrm = np.zeros((n, 2))
        if n == 0:
            return hit, nrm
        if self.walls:
            Wl = np.array(self.walls, float)
            reach = rad + self.WALL_R
            x0, y0, x1, y1 = Wl[:, 0], Wl[:, 1], Wl[:, 2], Wl[:, 3]
            near = ((pos[:, 0] > min(x0.min(), x1.min()) - reach) & (pos[:, 0] < max(x0.max(), x1.max()) + reach) &
                    (pos[:, 1] > min(y0.min(), y1.min()) - reach) & (pos[:, 1] < max(y0.max(), y1.max()) + reach))
            idx = np.nonzero(near)[0]
            if idx.size:
                px, py = pos[idx, 0][:, None], pos[idx, 1][:, None]
                dx, dy = x1 - x0, y1 - y0
                L2 = np.maximum(dx * dx + dy * dy, 1e-9)
                t = np.clip(((px - x0) * dx + (py - y0) * dy) / L2, 0, 1)
                ox, oy = px - (x0 + t * dx), py - (y0 + t * dy)
                d2 = ox * ox + oy * oy
                k = np.argmin(d2, axis=1)
                r_ = np.arange(idx.size)
                dm = d2[r_, k]
                sel = dm < reach * reach
                if sel.any():
                    r_, k, ii = r_[sel], k[sel], idx[sel]
                    d = np.sqrt(dm[sel])
                    uxx, uyy = ox[r_, k], oy[r_, k]
                    tiny = d < 1e-6
                    ln = np.sqrt(L2[k])
                    uxx = np.where(tiny, -dy[k] / ln, uxx / np.maximum(d, 1e-9))
                    uyy = np.where(tiny, dx[k] / ln, uyy / np.maximum(d, 1e-9))
                    cx = (x0[k] + np.clip(((pos[ii, 0] - x0[k]) * dx[k] + (pos[ii, 1] - y0[k]) * dy[k]) / L2[k], 0, 1) * dx[k])
                    cy = (y0[k] + np.clip(((pos[ii, 0] - x0[k]) * dx[k] + (pos[ii, 1] - y0[k]) * dy[k]) / L2[k], 0, 1) * dy[k])
                    pos[ii, 0] = cx + uxx * reach
                    pos[ii, 1] = cy + uyy * reach
                    hit[ii] = True
                    nrm[ii, 0], nrm[ii, 1] = uxx, uyy
        if self.pegs:
            pg = np.array(self.pegs)
            dx = pos[:, 0:1] - pg[None, :, 0]
            dy = pos[:, 1:2] - pg[None, :, 1]
            dist = np.sqrt(dx * dx + dy * dy) + 1e-9
            pen = (pg[None, :, 2] + rad) - dist
            kk = pen.argmax(1)
            ar = np.arange(n)
            pm = pen[ar, kk] > 0
            if pm.any():
                ii = ar[pm]
                k2 = kk[pm]
                ux, uy = dx[ii, k2] / dist[ii, k2], dy[ii, k2] / dist[ii, k2]
                reach = pg[k2, 2] + rad
                pos[ii, 0] = pg[k2, 0] + ux * reach
                pos[ii, 1] = pg[k2, 1] + uy * reach
                hit[ii] = True
                nrm[ii, 0], nrm[ii, 1] = ux, uy
        for l, t_, r, b in self.solids:
            x_, y_ = pos[:, 0], pos[:, 1]
            inside = (x_ > l - rad) & (x_ < r + rad) & (y_ > t_ - rad) & (y_ < b + rad)
            if inside.any():
                ii = np.nonzero(inside)[0]
                ds = np.stack([x_[ii] - (l - rad), (r + rad) - x_[ii], (y_[ii] - (t_ - rad)) * 0.45,
                               ((b + rad) - y_[ii]) * 1.8], 1)
                k = np.argmin(ds, axis=1)
                nx_ = np.where(k == 0, -1.0, np.where(k == 1, 1.0, 0.0))
                ny_ = np.where(k == 2, -1.0, np.where(k == 3, 1.0, 0.0))
                pos[ii, 0] = np.where(k == 0, l - rad, np.where(k == 1, r + rad, pos[ii, 0]))
                pos[ii, 1] = np.where(k == 2, t_ - rad, np.where(k == 3, b + rad, pos[ii, 1]))
                hit[ii] = True
                nrm[ii, 0], nrm[ii, 1] = nx_, ny_
        x, y = pos[:, 0], pos[:, 1]
        fast = np.zeros(n, bool)
        for l, t_, r, b in self.rects:
            fast |= (x >= l + rad) & (x <= r - rad) & (y >= t_ + rad) & (y <= b - rad)
        bad = np.nonzero(~fast)[0]
        if bad.size:
            bx, by = x[bad], y[bad]

            def ins(px, py):
                m = np.zeros(px.shape, bool)
                for l, t_, r, b in self.rects:
                    m |= (px >= l) & (px <= r) & (py >= t_) & (py <= b)
                return m
            ok = ins(bx - rad, by) & ins(bx + rad, by) & ins(bx, by - rad) & ins(bx, by + rad)
            bad, bx, by = bad[~ok], bx[~ok], by[~ok]
            if bad.size:
                bestd = np.full(bad.size, 1e30)
                bq = np.zeros((bad.size, 2))
                for l, t_, r, b in self.rects:
                    if r - l < 2 * rad or b - t_ < 2 * rad:
                        continue
                    qx = np.clip(bx, l + rad, r - rad)
                    qy = np.clip(by, t_ + rad, b - rad)
                    d2 = (qx - bx) ** 2 + (qy - by) ** 2
                    better = d2 < bestd
                    bestd = np.where(better, d2, bestd)
                    bq[better, 0], bq[better, 1] = qx[better], qy[better]
                d = np.sqrt(np.maximum(bestd, 1e-12))
                nrm[bad, 0] = (bq[:, 0] - bx) / d
                nrm[bad, 1] = (bq[:, 1] - by) / d
                pos[bad] = bq
                hit[bad] = True
        return hit, nrm

    def bounds(self):
        return (min(r[0] for r in self.rects), min(r[1] for r in self.rects),
                max(r[2] for r in self.rects), max(r[3] for r in self.rects))


# --------------------------------------------------------------- soft ball --

class Blob:
    """Pressure softbody: a ring of mass points + centre node, joined by springs."""
    kind = "ball"
    N = 28
    GRAB_K = 9000.0       # how hard the cursor pulls the grabbed nodes
    GRAB_C = 130.0        # damping, so it follows without wobbling
    GRAB_AMAX = 90000.0   # strongest pull per node (px/s^2): holds the ball against gravity and flings it
    GRAB_SIGMA = 1.4      # how much of the ball the pinch grips (in ball radii)
    GRAB_FLOOR = 0.3      # nodes far from the pinch still follow at this weight

    def __init__(self, cx, cy, r):
        self.r = r
        n = self.N
        self.px = [cx + r * math.cos(2 * math.pi * i / n) for i in range(n)] + [cx]
        self.py = [cy + r * math.sin(2 * math.pi * i / n) for i in range(n)] + [cy]
        self.vx = [0.0] * (n + 1)
        self.vy = [0.0] * (n + 1)
        side = 2 * r * math.sin(math.pi / n)
        self.springs = []
        for i in range(n):
            self.springs.append((i, (i + 1) % n, side, 7000.0, 40.0))
            self.springs.append((i, (i + 2) % n, 2 * r * math.sin(2 * math.pi / n), 1200.0, 20.0))
            self.springs.append((i, n, r, 500.0, 15.0))
        self.area0 = math.pi * r * r
        self.kp = 4000.0
        self.grab = None
        self.cx = cx
        self.cy = cy

    def centre(self):
        n = self.N
        return (sum(self.px[:n]) / n, sum(self.py[:n]) / n)

    def area(self):
        n = self.N
        a = 0.0
        for i in range(n):
            j = (i + 1) % n
            a += self.px[i] * self.py[j] - self.px[j] * self.py[i]
        return a / 2

    def mean_radius(self):
        cx, cy = self.centre()
        n = self.N
        return sum(math.hypot(self.px[i] - cx, self.py[i] - cy) for i in range(n)) / n

    def bbox(self, pad=0):
        n = self.N
        return (min(self.px[:n]) - pad, min(self.py[:n]) - pad,
                max(self.px[:n]) + pad, max(self.py[:n]) + pad)

    def contains(self, x, y, slack=1.15):
        cx, cy = self.centre()
        return math.hypot(x - cx, y - cy) < self.r * slack

    def start_grab(self, x, y):
        """Pinch the ball: nodes near the grab point are pulled hardest, the rest follow
        through the springs, so the ball sags, swings and is blocked by obstacles."""
        sig = self.GRAB_SIGMA * self.r
        w = [max(self.GRAB_FLOOR, math.exp(-(math.hypot(self.px[i] - x, self.py[i] - y) / sig) ** 2))
             for i in range(self.N + 1)]
        self.grab = [x, y, [(self.px[i] - x, self.py[i] - y) for i in range(self.N + 1)], w]

    def move_grab(self, x, y):
        if self.grab:
            self.grab[0], self.grab[1] = x, y

    def end_grab(self):
        self.grab = None

    def kick(self, ax, ay):
        for i in range(self.N + 1):
            self.vx[i] += ax
            self.vy[i] += ay

    def substep(self, h, arena, g):
        n = self.N
        px, py, vx, vy = self.px, self.py, self.vx, self.vy
        fx = [0.0] * (n + 1)
        fy = [0.0] * (n + 1)
        for i, j, rest, k, c in self.springs:
            dx, dy = px[j] - px[i], py[j] - py[i]
            d = math.hypot(dx, dy) or 1e-6
            ux, uy = dx / d, dy / d
            rv = (vx[j] - vx[i]) * ux + (vy[j] - vy[i]) * uy
            f = k * (d - rest) + c * rv
            fx[i] += f * ux; fy[i] += f * uy
            fx[j] -= f * ux; fy[j] -= f * uy
        a = self.area()
        if a > 1.0:
            p = self.kp * (self.area0 / a - 1.0) * 14.0
            for i in range(n):
                j = (i + 1) % n
                ex, ey = px[j] - px[i], py[j] - py[i]
                nx, ny = ey, -ex
                fx[i] += p * nx * 0.5; fy[i] += p * ny * 0.5
                fx[j] += p * nx * 0.5; fy[j] += p * ny * 0.5
        if self.grab:
            gx, gy, offs, wt = self.grab
            for i in range(n + 1):
                ax = self.GRAB_K * (gx + offs[i][0] - px[i]) - self.GRAB_C * vx[i]
                ay = self.GRAB_K * (gy + offs[i][1] - py[i]) - self.GRAB_C * vy[i]
                am = math.hypot(ax, ay)
                if am > self.GRAB_AMAX:
                    ax *= self.GRAB_AMAX / am
                    ay *= self.GRAB_AMAX / am
                fx[i] += wt[i] * ax
                fy[i] += wt[i] * ay
        e = 0.25
        for i in range(n + 1):
            vx[i] += fx[i] * h
            vy[i] += (fy[i] + g[1]) * h
            vx[i] += g[0] * h
            drag = 1.0 - 0.35 * h
            vx[i] *= drag; vy[i] *= drag
            sp = math.hypot(vx[i], vy[i])
            if sp > 7000:
                vx[i] *= 7000 / sp; vy[i] *= 7000 / sp
            px[i] += vx[i] * h
            py[i] += vy[i] * h
            hit = arena.push(px[i], py[i], 3.0)
            if hit:
                px[i], py[i], nx, ny = hit
                vn = vx[i] * nx + vy[i] * ny
                if vn < 0:
                    vx[i] -= (1 + e) * vn * nx
                    vy[i] -= (1 + e) * vn * ny
                f = 1 - 5 * h
                tx, ty = -ny, nx
                vt = vx[i] * tx + vy[i] * ty
                vx[i] -= vt * (1 - f) * tx
                vy[i] -= vt * (1 - f) * ty


# ------------------------------------------------------------- rigid body ---

def poly_area_centroid(pts):
    a = cx = cy = 0.0
    n = len(pts)
    for i in range(n):
        x0, y0 = pts[i]
        x1, y1 = pts[(i + 1) % n]
        c = x0 * y1 - x1 * y0
        a += c
        cx += (x0 + x1) * c
        cy += (y0 + y1) * c
    a /= 2
    return a, cx / (6 * a), cy / (6 * a)


def convex_hull(points):
    pts = sorted(set(points))
    if len(pts) <= 2:
        return pts
    def cross(o, a, b):
        return (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0])
    lo = []
    for p in pts:
        while len(lo) >= 2 and cross(lo[-2], lo[-1], p) <= 0:
            lo.pop()
        lo.append(p)
    up = []
    for p in reversed(pts):
        while len(up) >= 2 and cross(up[-2], up[-1], p) <= 0:
            up.pop()
        up.append(p)
    return lo[:-1] + up[:-1]


class Rigid:
    kind = "rigid"

    def __init__(self, verts, x, y, role="tertiary", pixbuf=None, density=1 / 350.0, surface=None):
        verts = convex_hull([(float(a), float(b)) for a, b in verts])
        area, cx, cy = poly_area_centroid(verts)
        if area < 0:
            verts.reverse()
            area, cx, cy = poly_area_centroid(verts)
        self.local = [(vx - cx, vy - cy) for vx, vy in verts]
        self.tex_origin = (-cx, -cy)
        self.pixbuf = pixbuf
        self.surface = surface
        self.sdf = None                      # pixel-perfect collision data (see rigid_from_mask)
        self.role = role
        self.m = max(1.0, area * density)
        n = len(self.local)
        num = den = 0.0
        for i in range(n):
            p, q = self.local[i], self.local[(i + 1) % n]
            c = p[0] * q[1] - p[1] * q[0]
            num += c * (p[0] ** 2 + p[1] ** 2 + p[0] * q[0] + p[1] * q[1] + q[0] ** 2 + q[1] ** 2)
            den += c
        self.I = max(1.0, self.m / 6 * num / den)
        self.rad = max(math.hypot(*p) for p in self.local)
        self.x, self.y = x, y
        self.a = random.uniform(-0.5, 0.5)
        self.vx = self.vy = self.w = 0.0
        self.grab = None
        self.held = False
        self._v = None
        self.refresh()

    @property
    def im(self):
        return 1.0 / self.m

    @property
    def iI(self):
        return 1.0 / self.I

    def refresh(self):
        c, s = math.cos(self.a), math.sin(self.a)
        self._c, self._s = c, s
        self._v = [(self.x + c * lx - s * ly, self.y + s * lx + c * ly) for lx, ly in self.local]

    def verts(self):
        return self._v

    def bbox(self, pad=0):
        xs = [p[0] for p in self._v]
        ys = [p[1] for p in self._v]
        return (min(xs) - pad, min(ys) - pad, max(xs) + pad, max(ys) + pad)

    def contact_points(self):
        """World-space points that collide with walls, pegs, windows and other bodies."""
        if self.sdf is None:
            return self._v
        c, s_, x, y = self._c, self._s, self.x, self.y
        return [(x + c * lx - s_ * ly, y + s_ * lx + c * ly) for lx, ly in self.sdf["samples"]]

    def sdf_query(self, wx, wy):
        """(signed distance, world normal x, y) at a world point; None if outside the mask's grid."""
        sd = self.sdf
        c, s_ = self._c, self._s
        dx, dy = wx - self.x, wy - self.y
        gx = ((c * dx + s_ * dy) - sd["ox"]) / sd["cell"]
        gy = ((-s_ * dx + c * dy) - sd["oy"]) / sd["cell"]
        if gx < 0 or gy < 0 or gx >= sd["w"] - 1 or gy >= sd["h"] - 1:
            return None
        ix, iy = int(gx), int(gy)
        fx, fy = gx - ix, gy - iy
        w00, w10, w01, w11 = (1 - fx) * (1 - fy), fx * (1 - fy), (1 - fx) * fy, fx * fy
        D, GX, GY = sd["d"], sd["gx"], sd["gy"]
        r0, r1 = iy, iy + 1
        d = D[r0][ix] * w00 + D[r0][ix + 1] * w10 + D[r1][ix] * w01 + D[r1][ix + 1] * w11
        lgx = GX[r0][ix] * w00 + GX[r0][ix + 1] * w10 + GX[r1][ix] * w01 + GX[r1][ix + 1] * w11
        lgy = GY[r0][ix] * w00 + GY[r0][ix + 1] * w10 + GY[r1][ix] * w01 + GY[r1][ix + 1] * w11
        n = math.hypot(lgx, lgy)
        if n < 1e-6:
            return d, 0.0, -1.0
        lgx, lgy = lgx / n, lgy / n
        return d, c * lgx - s_ * lgy, s_ * lgx + c * lgy

    def contains(self, x, y):
        if self.sdf is not None:
            q = self.sdf_query(x, y)
            return q is not None and q[0] < 1.0
        v = self._v
        n = len(v)
        for i in range(n):
            x0, y0 = v[i]
            x1, y1 = v[(i + 1) % n]
            if (x1 - x0) * (y - y0) - (y1 - y0) * (x - x0) < 0:
                return False
        return True

    def start_grab(self, x, y):
        dx, dy = x - self.x, y - self.y
        c, s = self._c, self._s
        self.grab = [(c * dx + s * dy, -s * dx + c * dy), x, y]

    def move_grab(self, x, y):
        if self.grab:
            self.grab[1], self.grab[2] = x, y

    def end_grab(self):
        self.grab = None

    def kick(self, ax, ay):
        self.vx += ax; self.vy += ay
        self.w += random.uniform(-6, 6)

    JOINT_K = 2000.0      # spring pulling the grabbed point to the cursor
    JOINT_C = 70.0        # damping of that point's velocity
    JOINT_AMAX = 150000.0 # strongest pull (px/s^2): lifts and flings, but it is still a force, not a teleport

    def integrate(self, h, g):
        self.vx += g[0] * h               # gravity always applies, even while held
        self.vy += g[1] * h
        if self.grab:                     # a mouse joint: finite force at the grabbed point only
            (lx, ly), tx, ty = self.grab
            c, s = self._c, self._s
            rx, ry = c * lx - s * ly, s * lx + c * ly
            vpx, vpy = self.vx - self.w * ry, self.vy + self.w * rx
            ax = self.JOINT_K * (tx - (self.x + rx)) - self.JOINT_C * vpx
            ay = self.JOINT_K * (ty - (self.y + ry)) - self.JOINT_C * vpy
            am = math.hypot(ax, ay)
            if am > self.JOINT_AMAX:
                ax *= self.JOINT_AMAX / am
                ay *= self.JOINT_AMAX / am
            self.vx += ax * h
            self.vy += ay * h
            self.w += (rx * ay - ry * ax) * (self.m / self.I) * h
        self.vx *= 1 - 0.12 * h
        self.vy *= 1 - 0.12 * h
        self.w *= 1 - 0.5 * h
        sp = math.hypot(self.vx, self.vy)
        if sp > 6000:
            self.vx *= 6000 / sp
            self.vy *= 6000 / sp
        self.w = max(-25.0, min(25.0, self.w))
        if not self.grab and math.hypot(self.vx, self.vy) < 30 and abs(self.w) < 0.5:
            k = max(0.0, 1 - 6 * h)           # settle instead of creeping forever
            self.vx *= k
            self.w *= k
        self.x += self.vx * h
        self.y += self.vy * h
        self.a += self.w * h
        self.refresh()

    def shift(self, dx, dy):
        self.x += dx
        self.y += dy
        self._v = [(px + dx, py + dy) for px, py in self._v]


def rigid_from_mask(mask, cell, x, y, role="tertiary", pixbuf=None, surface=None, density=1 / 350.0):
    """A rigid body whose collision shape is the exact silhouette of a boolean mask (cell px per cell),
    via a signed-distance grid: concave shapes, holes and thin arms are solid exactly where the pixels are."""
    if np is None:
        return None
    mask = np.asarray(mask, bool)
    ys, xs = np.nonzero(mask)
    if len(xs) < 6:
        return None
    padm = np.pad(mask, 1)
    inner = padm[:-2, 1:-1] & padm[2:, 1:-1] & padm[1:-1, :-2] & padm[1:-1, 2:]
    by, bx = np.nonzero(mask & ~inner)
    corners = set()
    for r, c in zip(by.tolist(), bx.tolist()):
        for dx in (0, 1):
            for dy in (0, 1):
                corners.add(((c + dx) * cell, (r + dy) * cell))
    hull = convex_hull(list(corners))
    cxm, cym = float(((xs + 0.5) * cell).mean()), float(((ys + 0.5) * cell).mean())
    b = Rigid(hull, x, y, role=role, pixbuf=pixbuf, surface=surface, density=density)
    hcx, hcy = -b.tex_origin[0], -b.tex_origin[1]            # the hull centroid Rigid() used
    sx, sy = cxm - hcx, cym - hcy
    b.local = [(lx - sx, ly - sy) for lx, ly in b.local]
    b.tex_origin = (-cxm, -cym)
    mc = density * cell * cell
    rx, ry = (xs + 0.5) * cell - cxm, (ys + 0.5) * cell - cym
    fill = len(xs) * cell * cell
    hull_area = abs(poly_area_centroid(hull)[0])
    k = max(1.0, 0.65 * hull_area / fill)          # a hollow shape (a cup) weighs like a solid of its size
    b.m = max(1.0, fill * density * k)
    b.I = max(1.0, float(mc * k * ((rx * rx + ry * ry).sum() + len(xs) * cell * cell / 6.0)))
    b.rad = max(math.hypot(*p) for p in b.local)

    pad = 3
    pm = np.pad(mask, pad)
    H, W = pm.shape
    gys, gxs = np.mgrid[0:H, 0:W]
    ccx = (gxs + 0.5 - pad) * cell - cxm                 # local coordinates of every grid cell centre
    ccy = (gys + 0.5 - pad) * cell - cym
    q = np.pad(pm, 1)
    four = q[:-2, 1:-1] | q[2:, 1:-1] | q[1:-1, :-2] | q[1:-1, 2:]
    full4 = q[:-2, 1:-1] & q[2:, 1:-1] & q[1:-1, :-2] & q[1:-1, 2:]
    fb = pm & ~full4                                       # filled cells on the edge
    eb = ~pm & four                                        # empty cells touching the shape
    Bf = np.stack([ccx[fb], ccy[fb]], 1)
    Be = np.stack([ccx[eb], ccy[eb]], 1)
    pts = np.stack([ccx.ravel(), ccy.ravel()], 1)

    def nearest(P, B):
        out = np.empty(len(P))
        for i in range(0, len(P), 600):
            d = P[i:i + 600, None, :] - B[None, :, :]
            out[i:i + 600] = np.sqrt((d * d).sum(2)).min(1)
        return out
    dist = np.where(pm.ravel(), -(nearest(pts, Be) - 0.5 * cell), nearest(pts, Bf) - 0.5 * cell).reshape(H, W)
    gyy, gxx = np.gradient(dist, cell)
    # boundary sample points ~6 px apart, moved onto the true edge
    samples, taken = [], {}
    order = np.argwhere(fb)
    for r, c in order.tolist():
        px, py = ccx[r, c], ccy[r, c]
        key = (int(px // 6), int(py // 6))
        if any((key[0] + i, key[1] + j) in taken and
               math.hypot(px - taken[(key[0] + i, key[1] + j)][0], py - taken[(key[0] + i, key[1] + j)][1]) < 6.0
               for i in (-1, 0, 1) for j in (-1, 0, 1)):
            continue
        n = math.hypot(gxx[r, c], gyy[r, c]) or 1.0
        sp = (px + 0.45 * cell * gxx[r, c] / n, py + 0.45 * cell * gyy[r, c] / n)
        taken[key] = sp
        samples.append(sp)
    b.sdf = {"d": dist.tolist(), "gx": gxx.tolist(), "gy": gyy.tolist(), "np": (dist, gxx, gyy),
             "ox": (0.5 - pad) * cell - cxm, "oy": (0.5 - pad) * cell - cym, "cell": float(cell),
             "w": W, "h": H, "samples": samples}
    return b


def mask_from_alpha(alpha, cell=3, thresh=100):
    """Downsample a uint8 alpha plane (rows, cols) to a boolean grid of `cell`-pixel blocks."""
    if np is None:
        return None
    n_r, n_c = alpha.shape[0] // cell, alpha.shape[1] // cell
    if n_r < 3 or n_c < 3:
        return None
    blocks = (alpha[:n_r * cell, :n_c * cell] > thresh).reshape(n_r, cell, n_c, cell).mean((1, 3))
    return blocks > 0.5


def _poly_depth(Q, px, py):
    """(depth, outward normal) of a point inside convex body Q (its shallowest edge), or None."""
    qv = Q.verts()
    nq = len(qv)
    best, bn = 1e30, None
    for i in range(nq):
        x0, y0 = qv[i]
        x1, y1 = qv[(i + 1) % nq]
        ex, ey = x1 - x0, y1 - y0
        ln = math.hypot(ex, ey) or 1.0
        nx, ny = ey / ln, -ex / ln
        d = (px - x0) * nx + (py - y0) * ny
        if d > 0:
            return None
        if -d < best:
            best, bn = -d, (nx, ny)
    return (best, bn) if bn else None


def _poly_push(Q, px, py, R):
    """(nx, ny, depth) to push a point of radius R out of convex body Q, or None if it is clear."""
    qv = Q.verts()
    nq = len(qv)
    best, bn = 1e30, None
    for i in range(nq):
        x0, y0 = qv[i]
        x1, y1 = qv[(i + 1) % nq]
        ex, ey = x1 - x0, y1 - y0
        ln = math.hypot(ex, ey) or 1.0
        nx, ny = ey / ln, -ex / ln
        d = (px - x0) * nx + (py - y0) * ny
        if d > R:
            return None
        if R - d < best:
            best, bn = R - d, (nx, ny)
    return (bn[0], bn[1], best) if bn else None


def _sdf_pair(A, B):
    """Collision where at least one body is pixel-perfect: sample points of each against the other."""
    if math.hypot(A.x - B.x, A.y - B.y) > A.rad + B.rad:
        return
    for P, Q in ((A, B), (B, A)):
        pxs, pys = P.x, P.y
        for (px, py) in P.contact_points():
            px += P.x - pxs
            py += P.y - pys
            if Q.sdf is not None:
                r = Q.sdf_query(px, py)
                if r is None or r[0] >= 0:
                    continue
                depth, n = -r[0], (r[1], r[2])
            else:
                r = _poly_depth(Q, px, py)
                if r is None:
                    continue
                depth, n = r
            contact(P, Q, (px, py), n, depth)


def contact(P, Q, pt, n, depth, e=0.2, mu=0.5):
    """Resolve one contact. n points from Q towards P. Either may be a Rigid or a
    PointMass-like object exposing x,y,vx,vy,w,im,iI."""
    iP, iQ = P.im, Q.im
    tot = iP + iQ
    if tot == 0:
        return
    depth = min(depth, 40.0)           # a squeeze (window vs screen edge) must not launch anything
    P.shift(n[0] * depth * iP / tot, n[1] * depth * iP / tot)
    Q.shift(-n[0] * depth * iQ / tot, -n[1] * depth * iQ / tot)
    rpx, rpy = pt[0] - P.x, pt[1] - P.y
    rqx, rqy = pt[0] - Q.x, pt[1] - Q.y
    nx, ny = n
    vpx, vpy = P.vx - P.w * rpy, P.vy + P.w * rpx
    vqx, vqy = Q.vx - Q.w * rqy, Q.vy + Q.w * rqx
    rvx, rvy = vpx - vqx, vpy - vqy
    vn = rvx * nx + rvy * ny
    if vn >= 0:
        return
    rnp = rpx * ny - rpy * nx
    rnq = rqx * ny - rqy * nx
    den = iP + iQ + rnp * rnp * P.iI + rnq * rnq * Q.iI
    j = -(1 + e) * vn / den
    P.vx += j * nx * iP; P.vy += j * ny * iP; P.w += rnp * j * P.iI
    Q.vx -= j * nx * iQ; Q.vy -= j * ny * iQ; Q.w -= rnq * j * Q.iI
    tx, ty = -ny, nx
    vt = rvx * tx + rvy * ty
    rtp = rpx * ty - rpy * tx
    rtq = rqx * ty - rqy * tx
    dt_ = iP + iQ + rtp * rtp * P.iI + rtq * rtq * Q.iI
    jt = max(-mu * j, min(mu * j, -vt / dt_))
    P.vx += jt * tx * iP; P.vy += jt * ty * iP; P.w += rtp * jt * P.iI
    Q.vx -= jt * tx * iQ; Q.vy -= jt * ty * iQ; Q.w -= rtq * jt * Q.iI


class Wall:
    """Immovable stand-in used for contacts against the arena."""
    im = 0.0
    iI = 0.0
    x = y = vx = vy = w = 0.0

    def shift(self, dx, dy):
        pass


WALL = Wall()


def rigid_vs_arena(b, arena):
    for _ in range(2):
        v = b.verts()
        pts = list(b.contact_points())
        if arena.walls and b.sdf is None:
            pts += [((v[i][0] + v[(i + 1) % len(v)][0]) / 2, (v[i][1] + v[(i + 1) % len(v)][1]) / 2)
                    for i in range(len(v))]
        bx0, by0 = b.x, b.y
        for (px, py) in pts:
            px += b.x - bx0                     # earlier contacts already shifted the body: use fresh positions
            py += b.y - by0
            hit = arena.push(px, py, 0.0)
            if hit:
                qx, qy, nx, ny = hit
                WALL.x, WALL.y = qx, qy
                contact(b, WALL, (px, py), (nx, ny), math.hypot(qx - px, qy - py), e=0.2, mu=0.6)


def rigid_vs_rigid(A, B):
    """Separating-axis test: one shared contact normal for the pair."""
    if math.hypot(A.x - B.x, A.y - B.y) > A.rad + B.rad:
        return
    if A.sdf is not None or B.sdf is not None:
        return _sdf_pair(A, B)
    best = None
    for R, I in ((A, B), (B, A)):
        rv, iv = R.verts(), I.verts()
        nr = len(rv)
        for i in range(nr):
            x0, y0 = rv[i]
            x1, y1 = rv[(i + 1) % nr]
            ex, ey = x1 - x0, y1 - y0
            ln = math.hypot(ex, ey) or 1.0
            nx, ny = ey / ln, -ex / ln
            d = min((v[0] - x0) * nx + (v[1] - y0) * ny for v in iv)
            if d > 0:
                return                      # a gap: no contact
            if best is None or -d < best[0]:
                best = (-d, nx, ny, x0, y0, ln, R, I)
    pen, nx, ny, x0, y0, ln, R, I = best
    tx, ty = -ny, nx
    cand = []
    for k, v in enumerate(I.verts()):
        dist = (v[0] - x0) * nx + (v[1] - y0) * ny
        t = (v[0] - x0) * tx + (v[1] - y0) * ty
        if dist < 0 and -4.0 <= t <= ln + 4.0:
            cand.append(k)
    if not cand:
        cand = [min(range(len(I.local)), key=lambda k: (I.verts()[k][0] - x0) * nx + (I.verts()[k][1] - y0) * ny)]
    for k in cand:
        v = I.verts()[k]
        dep = -((v[0] - x0) * nx + (v[1] - y0) * ny)
        if dep > 0:
            contact(I, R, v, (nx, ny), dep)


class Node:
    """A soft-ball ring node seen as a tiny rigid point mass."""
    iI = 0.0
    w = 0.0

    def __init__(self, ball, i, m=1.2):
        self.ball, self.i = ball, i
        self.im = 1.0 / m

    @property
    def x(self):
        return self.ball.px[self.i]

    @property
    def y(self):
        return self.ball.py[self.i]

    @property
    def vx(self):
        return self.ball.vx[self.i]

    @vx.setter
    def vx(self, v):
        self.ball.vx[self.i] = v

    @property
    def vy(self):
        return self.ball.vy[self.i]

    @vy.setter
    def vy(self, v):
        self.ball.vy[self.i] = v

    def shift(self, dx, dy):
        self.ball.px[self.i] += dx
        self.ball.py[self.i] += dy


def ball_vs_rigid(ball, body):
    cx, cy = ball.centre()
    if math.hypot(cx - body.x, cy - body.y) > ball.r * 1.6 + body.rad:
        return
    if body.sdf is not None:
        for i in range(ball.N):
            q = body.sdf_query(ball.px[i], ball.py[i])
            if q is not None and q[0] < 0:
                contact(Node(ball, i), body, (ball.px[i], ball.py[i]), (q[1], q[2]), -q[0], e=0.15, mu=0.4)
        return
    bv = body.verts()
    nb = len(bv)
    for i in range(ball.N):
        px, py = ball.px[i], ball.py[i]
        best, bn = 1e30, None
        for k in range(nb):
            x0, y0 = bv[k]
            x1, y1 = bv[(k + 1) % nb]
            ex, ey = x1 - x0, y1 - y0
            ln = math.hypot(ex, ey) or 1.0
            nx, ny = ey / ln, -ex / ln
            d = (px - x0) * nx + (py - y0) * ny
            if d > 0:
                best = None
                break
            if -d < best:
                best, bn = -d, (nx, ny)
        if best is None or bn is None:
            continue
        contact(Node(ball, i), body, (px, py), bn, best, e=0.15, mu=0.4)
        bv = body.verts()


def _in_ring(x, y, qx, qy):
    inside = False
    n = len(qx)
    j = n - 1
    for k in range(n):
        if (qy[k] > y) != (qy[j] > y) and x < (qx[j] - qx[k]) * (y - qy[k]) / (qy[j] - qy[k] + 1e-12) + qx[k]:
            inside = not inside
        j = k
    return inside


def ball_vs_ball(A, B, e=0.12, mu=0.3, iters=1):
    """Soft body vs soft body: a node that has entered the other ball is pushed out along the nearest
    edge of that ball's skin, and the impulse is shared by the two skin nodes of that edge
    (equal node masses), so momentum is conserved and nothing gains energy."""
    ac, bc = A.centre(), B.centre()
    if math.hypot(ac[0] - bc[0], ac[1] - bc[1]) > (A.mean_radius() + B.mean_radius()) * 1.35 + 20:
        return
    for _ in range(iters):
        for P, Q in ((A, B), (B, A)):
            n = Q.N
            qx, qy = Q.px, Q.py
            qcx, qcy = Q.centre()
            rq = Q.mean_radius() * 1.5
            for i in range(P.N):
                x, y = P.px[i], P.py[i]
                if (x - qcx) ** 2 + (y - qcy) ** 2 > rq * rq or not _in_ring(x, y, qx, qy):
                    continue
                best = None
                for j in range(n):
                    k = (j + 1) % n
                    ex, ey = qx[k] - qx[j], qy[k] - qy[j]
                    L2 = ex * ex + ey * ey or 1e-9
                    t = max(0.0, min(1.0, ((x - qx[j]) * ex + (y - qy[j]) * ey) / L2))
                    cx, cy = qx[j] + t * ex, qy[j] + t * ey
                    d2 = (x - cx) ** 2 + (y - cy) ** 2
                    if best is None or d2 < best[0]:
                        best = (d2, j, k, t, cx, cy)
                d2, j, k, t, cx, cy = best
                d = math.sqrt(d2)
                if d < 1e-6:
                    continue
                nx, ny = (cx - x) / d, (cy - y) / d          # outward: from the node to the skin
                depth = min(d, 12.0)
                wj, wk = (1 - t), t
                wsum = 1.0 + wj * wj + wk * wk              # effective inverse mass (all node masses = 1)
                # separate the node and the edge, in proportion to their inverse masses
                P.px[i] += nx * depth / wsum
                P.py[i] += ny * depth / wsum
                dE = depth * (wj * wj + wk * wk) / wsum
                q2 = wj * wj + wk * wk
                Q.px[j] -= nx * dE * wj / q2
                Q.py[j] -= ny * dE * wj / q2
                Q.px[k] -= nx * dE * wk / q2
                Q.py[k] -= ny * dE * wk / q2
                # velocity: only if they are approaching along the contact normal
                vcx = wj * Q.vx[j] + wk * Q.vx[k]
                vcy = wj * Q.vy[j] + wk * Q.vy[k]
                rvx, rvy = P.vx[i] - vcx, P.vy[i] - vcy
                vn = rvx * nx + rvy * ny
                if vn < 0:
                    jn = -(1 + e) * vn / wsum
                    P.vx[i] += jn * nx
                    P.vy[i] += jn * ny
                    Q.vx[j] -= jn * wj * nx
                    Q.vy[j] -= jn * wj * ny
                    Q.vx[k] -= jn * wk * nx
                    Q.vy[k] -= jn * wk * ny
                    tx, ty = -ny, nx
                    vt = rvx * tx + rvy * ty
                    jt = max(-mu * jn, min(mu * jn, -vt * 0.5 / wsum))
                    P.vx[i] += jt * tx
                    P.vy[i] += jt * ty
                    Q.vx[j] -= jt * wj * tx
                    Q.vy[j] -= jt * wj * ty
                    Q.vx[k] -= jt * wk * tx
                    Q.vy[k] -= jt * wk * ty


# ----------------------------------------------------------------- liquid ---

class LiquidPy:
    """Double-density relaxation fluid (Clavet et al.), pure Python fallback."""
    H = 18.0          # interaction radius
    SPACING = 9.0     # rest spacing between particles
    R = 4.0           # collision radius against walls/objects
    CAP = 360         # oldest particles are recycled beyond this
    K = 1500.0
    K_NEAR = 5000.0
    SIGMA = 100.0     # viscosity
    MAX_PUSH = 3.0    # px a particle may be corrected per step
    COH = 1.0         # how much negative pressure (cohesion/surface tension) is allowed
    WALL_DAMP = 0.6   # tangential damping on contact (water clings a little)

    def __init__(self):
        self.p = []          # [x, y, vx, vy, prev_x, prev_y]
        self.pairs = []      # (i, j) close pairs from the last step, for drawing
        H, s = self.H, self.SPACING
        rho = near = 0.0
        for i in range(-3, 4):
            for j in range(-3, 4):
                d = s * math.hypot(i, j)
                if 0 < d < H:
                    q = 1 - d / H
                    rho += q * q
                    near += q * q * q
        self.rho0, self.near0 = rho, near

    def __len__(self):
        return len(self.p)

    def clear(self):
        self.p.clear()
        self.pairs = []

    def kick(self, ax, ay):
        for q in self.p:
            q[2] += random.uniform(-ax, ax)
            q[3] += random.uniform(-ay, -ay / 7)

    def _trim(self):
        extra = len(self.p) - self.CAP
        if extra > 0:
            del self.p[:extra]

    def spawn(self, cx, cy, n):
        k = max(1, int(math.sqrt(n)))
        d = self.SPACING
        for i in range(n):
            self.p.append([cx + (i % k - k / 2) * d + random.uniform(-.8, .8),
                           cy + (i // k) * d + random.uniform(-.8, .8),
                           random.uniform(-20, 20), random.uniform(0, 30), 0.0, 0.0])
        self._trim()

    def pour(self, x, y, n=3):
        for _ in range(n):
            self.p.append([x + random.uniform(-6, 6), y + random.uniform(-4, 4),
                           random.uniform(-40, 40), random.uniform(80, 200), 0.0, 0.0])
        self._trim()

    def step(self, dt, arena, g, balls, bodies):
        P = self.p
        n = len(P)
        if not n:
            self.pairs = []
            return
        vmax = max(math.hypot(q[2], q[3]) for q in P)
        k = 1 + int(vmax * dt / 9.0)              # fast splashes get finer steps so nothing tunnels
        k = max(k, 2 if n < 160 else 1)
        k = min(k, 4)
        for _ in range(k):
            self._substep(dt / k, arena, g, balls, bodies)

    def _substep(self, dt, arena, g, balls, bodies):
        P = self.p
        H = self.H
        H2 = H * H
        gx, gy = g[0] * dt, g[1] * dt
        for q in P:
            q[2] += gx
            q[3] += gy
        grid = {}
        for idx, q in enumerate(P):
            grid.setdefault((int(q[0] // H), int(q[1] // H)), []).append(idx)
        pairs = []
        for (cx, cy), cell in grid.items():
            for ox, oy in ((0, 0), (1, 0), (0, 1), (1, 1), (-1, 1)):
                other = grid.get((cx + ox, cy + oy))
                if other is None:
                    continue
                if ox == 0 and oy == 0:
                    for ia in range(len(cell)):
                        a = cell[ia]
                        pa = P[a]
                        for ib in range(ia + 1, len(cell)):
                            b = cell[ib]
                            dx, dy = P[b][0] - pa[0], P[b][1] - pa[1]
                            if dx * dx + dy * dy < H2:
                                pairs.append((a, b))
                else:
                    for a in cell:
                        pa = P[a]
                        for b in other:
                            dx, dy = P[b][0] - pa[0], P[b][1] - pa[1]
                            if dx * dx + dy * dy < H2:
                                pairs.append((a, b))
        sig = self.SIGMA * dt
        for a, b in pairs:                                   # viscosity
            pa, pb = P[a], P[b]
            dx, dy = pb[0] - pa[0], pb[1] - pa[1]
            r = math.sqrt(dx * dx + dy * dy) or 1e-6
            ux, uy = dx / r, dy / r
            u = (pa[2] - pb[2]) * ux + (pa[3] - pb[3]) * uy
            if u > 0:
                i = (1 - r / H) * sig * u * 0.5
                pa[2] -= i * ux; pa[3] -= i * uy
                pb[2] += i * ux; pb[3] += i * uy
        for q in P:                                          # predict
            q[4], q[5] = q[0], q[1]
            q[0] += q[2] * dt
            q[1] += q[3] * dt
        rho = [0.0] * len(P)
        near = [0.0] * len(P)
        data = []
        for a, b in pairs:                                   # densities
            pa, pb = P[a], P[b]
            dx, dy = pb[0] - pa[0], pb[1] - pa[1]
            r2 = dx * dx + dy * dy
            if r2 >= H2:
                continue
            r = math.sqrt(r2) or 1e-6
            q1 = 1 - r / H
            qq = q1 * q1
            rho[a] += qq; rho[b] += qq
            qqq = qq * q1
            near[a] += qqq; near[b] += qqq
            data.append((a, b, dx / r, dy / r, q1))
        k, kn, r0, n0 = self.K * dt * dt, self.K_NEAR * dt * dt, self.rho0, self.near0
        kc = k * r0 * self.COH
        close = []
        ddx = [0.0] * len(P)
        ddy = [0.0] * len(P)
        sp = self.SPACING * 1.45
        for a, b, ux, uy, q1 in data:                        # relaxation
            Pa = k * (rho[a] - r0)
            Pb = k * (rho[b] - r0)
            if Pa < -kc: Pa = -kc
            if Pb < -kc: Pb = -kc
            Na, Nb = kn * near[a], kn * near[b]
            d = (0.5 * (Pa + Pb)) * q1 + (0.5 * (Na + Nb)) * q1 * q1
            hx, hy = d * ux * 0.5, d * uy * 0.5
            ddx[a] -= hx; ddy[a] -= hy
            ddx[b] += hx; ddy[b] += hy
            if (1 - q1) * H < sp:
                close.append((a, b))
        self.pairs = close
        lim = self.MAX_PUSH
        for i, q in enumerate(P):                            # cap the correction so impacts don't splash wildly
            ax, ay = ddx[i], ddy[i]
            m = math.sqrt(ax * ax + ay * ay)
            if m > lim:
                ax *= lim / m; ay *= lim / m
            q[0] += ax; q[1] += ay
        inv = 1.0 / dt
        R = self.R
        for q in P:
            hit = arena.push(q[0], q[1], R)
            if hit:
                q[0], q[1] = hit[0], hit[1]
            q[2] = (q[0] - q[4]) * inv
            q[3] = (q[1] - q[5]) * inv
            if hit:
                nx, ny = hit[2], hit[3]
                vn = q[2] * nx + q[3] * ny
                if vn < 0:
                    q[2] -= 1.1 * vn * nx
                    q[3] -= 1.1 * vn * ny
                tx, ty = -ny, nx
                vt = q[2] * tx + q[3] * ty
                q[2] -= vt * (1 - self.WALL_DAMP) * tx
                q[3] -= vt * (1 - self.WALL_DAMP) * ty
            s2 = q[2] * q[2] + q[3] * q[3]
            if s2 > 1800 * 1800:
                f = 1800 / math.sqrt(s2)
                q[2] *= f; q[3] *= f
        for ball in balls:
            cx, cy = ball.centre()
            rr = ball.mean_radius() + R
            for q in P:
                dx, dy = q[0] - cx, q[1] - cy
                if dx * dx + dy * dy < rr * rr:
                    d = math.hypot(dx, dy) or 1e-6
                    ux, uy = dx / d, dy / d
                    q[0] = cx + ux * rr
                    q[1] = cy + uy * rr
                    vn = q[2] * ux + q[3] * uy
                    if vn < 0:
                        q[2] -= 1.2 * vn * ux
                        q[3] -= 1.2 * vn * uy
        for body in bodies:
            bv = body.verts()
            nb = len(bv)
            for q in P:
                if math.hypot(q[0] - body.x, q[1] - body.y) > body.rad + R:
                    continue
                best, bn = 1e30, None
                for kk in range(nb):
                    x0, y0 = bv[kk]
                    x1, y1 = bv[(kk + 1) % nb]
                    ex, ey = x1 - x0, y1 - y0
                    ln = math.hypot(ex, ey) or 1.0
                    nx, ny = ey / ln, -ex / ln
                    d = (q[0] - x0) * nx + (q[1] - y0) * ny
                    if d > R:
                        best = None
                        break
                    if R - d < best:
                        best, bn = R - d, (nx, ny)
                if best is None or bn is None:
                    continue
                q[0] += bn[0] * best
                q[1] += bn[1] * best
                vn = q[2] * bn[0] + q[3] * bn[1]
                if vn < 0:
                    q[2] -= 1.1 * vn * bn[0]
                    q[3] -= 1.1 * vn * bn[1]


class LiquidNP:
    """Double-density relaxation fluid on numpy: thousands of particles that flow, pool,
    cling and drip, drawn as a smooth metaball surface."""
    H = 14.0
    SPACING = 7.0
    R = 3.1
    CAP = 1600
    K = 1200.0
    K_NEAR = 4000.0
    SIGMA = 100.0
    COH = 1.0
    WALL_DAMP = 0.6
    MAX_PUSH = 2.4
    VMAX = 1500.0

    def __init__(self):
        self.pos = np.zeros((0, 2))
        self.vel = np.zeros((0, 2))
        H, s = self.H, self.SPACING
        rho = near = 0.0
        for i in range(-3, 4):
            for j in range(-3, 4):
                d = s * math.hypot(i, j)
                if 0 < d < H:
                    q = 1 - d / H
                    rho += q * q
                    near += q * q * q
        self.rho0, self.near0 = rho, near

    def __len__(self):
        return len(self.pos)

    def clear(self):
        self.pos = np.zeros((0, 2))
        self.vel = np.zeros((0, 2))

    def _add(self, pos, vel):
        self.pos = np.concatenate([self.pos, pos])[-self.CAP:]
        self.vel = np.concatenate([self.vel, vel])[-self.CAP:]

    def spawn(self, cx, cy, n):
        k = max(1, int(math.sqrt(n)))
        d = self.SPACING
        i = np.arange(n)
        pos = np.stack([cx + (i % k - k / 2) * d, cy + (i // k) * d], 1) + np.random.uniform(-.8, .8, (n, 2))
        self._add(pos, np.random.uniform(-20, 20, (n, 2)) * [1, 0] + [0, 20])

    def pour(self, x, y, n=4):
        """Emit one row of `n` evenly spaced particles per call. The downward speed equals one particle
        spacing per 1/60 s, so successive rows are spaced like resting water: no overlap, no squirting."""
        d = self.SPACING
        xs = x + (np.arange(n) - (n - 1) / 2) * d
        pos = np.stack([xs + np.random.uniform(-0.6, 0.6, n), np.full(n, y) + np.random.uniform(-0.6, 0.6, n)], 1)
        vel = np.stack([np.random.uniform(-8, 8, n), np.full(n, d * 60.0)], 1)
        self._add(pos, vel)

    def kick(self, ax, ay):
        n = len(self.pos)
        self.vel += np.stack([np.random.uniform(-ax, ax, n), np.random.uniform(-ay, -ay / 7, n)], 1)

    def _pairs(self):
        pos, H = self.pos, self.H
        n = len(pos)
        cell = np.floor(pos / H).astype(np.int64) + (1 << 18)
        M = 1 << 20
        key = cell[:, 0] * M + cell[:, 1]
        order = np.argsort(key, kind="stable")
        sk = key[order]
        I, J = [], []
        ar = np.arange(n)
        for dx, dy in ((0, 0), (1, 0), (0, 1), (1, 1), (-1, 1)):
            tk = sk + (dx * M + dy)
            lo = np.searchsorted(sk, tk, "left")
            hi = np.searchsorted(sk, tk, "right")
            if dx == 0 and dy == 0:
                lo = ar + 1
            cnt = np.maximum(hi - lo, 0)
            tot = int(cnt.sum())
            if tot == 0:
                continue
            ii = np.repeat(ar, cnt)
            offs = np.arange(tot) - np.repeat(np.cumsum(cnt) - cnt, cnt)
            jj = np.repeat(lo, cnt) + offs
            I.append(order[ii])
            J.append(order[jj])
        if not I:
            return np.zeros(0, int), np.zeros(0, int)
        i, j = np.concatenate(I), np.concatenate(J)
        d = pos[j] - pos[i]
        m = (d * d).sum(1) < H * H
        return i[m], j[m]

    def step(self, dt, arena, g, balls, bodies):
        n = len(self.pos)
        if n == 0:
            return
        sp2 = (self.vel ** 2).sum(1)
        kth = max(0, n - 1 - n // 50)                    # 98th-percentile speed: one stray droplet shouldn't
        vmax = float(math.sqrt(np.partition(sp2, kth)[kth]))   # make the whole body of water sub-step
        k = min(3, max(1 + int(vmax * dt / 16.0), 2 if n < 250 else 1))      # finer steps only for fast splashes
        for _ in range(k):
            self._substep(dt / k, arena, g, balls, bodies)

    def _substep(self, dt, arena, g, balls, bodies):
        pos, vel, H = self.pos, self.vel, self.H
        n = len(pos)
        vel[:, 0] += g[0] * dt
        vel[:, 1] += g[1] * dt
        i, j = self._pairs()
        if i.size:
            d = pos[j] - pos[i]
            r = np.maximum(np.sqrt((d * d).sum(1)), 1e-6)
            uh = d / r[:, None]
            rel = ((vel[i] - vel[j]) * uh).sum(1)
            imp = np.where(rel > 0, (1 - r / H) * self.SIGMA * dt * rel * 0.5, 0.0)
            ix, iy = imp * uh[:, 0], imp * uh[:, 1]
            vel[:, 0] += np.bincount(j, ix, n) - np.bincount(i, ix, n)
            vel[:, 1] += np.bincount(j, iy, n) - np.bincount(i, iy, n)
        prev = pos.copy()
        pos += vel * dt
        if i.size:
            d = pos[j] - pos[i]
            r2 = (d * d).sum(1)
            m = r2 < H * H
            i2, j2, d = i[m], j[m], d[m]
            r = np.maximum(np.sqrt(r2[m]), 1e-6)
            uh = d / r[:, None]
            q1 = 1 - r / H
            qq = q1 * q1
            rho = np.bincount(i2, qq, n) + np.bincount(j2, qq, n)
            near = np.bincount(i2, qq * q1, n) + np.bincount(j2, qq * q1, n)
            k_, kn = self.K * dt * dt, self.K_NEAR * dt * dt
            P = np.maximum(k_ * (rho - self.rho0), -k_ * self.rho0 * self.COH)
            N = kn * near
            dd = 0.5 * (P[i2] + P[j2]) * q1 + 0.5 * (N[i2] + N[j2]) * qq
            hx, hy = dd * uh[:, 0] * 0.5, dd * uh[:, 1] * 0.5
            dx = np.bincount(j2, hx, n) - np.bincount(i2, hx, n)
            dy = np.bincount(j2, hy, n) - np.bincount(i2, hy, n)
            mg = np.sqrt(dx * dx + dy * dy)
            sc = np.where(mg > self.MAX_PUSH, self.MAX_PUSH / np.maximum(mg, 1e-9), 1.0)
            pos[:, 0] += dx * sc
            pos[:, 1] += dy * sc
        if arena.walls:                       # swept test: a fast particle must not jump through a thin wall
            fast = np.nonzero(((pos - prev) ** 2).sum(1) > 100.0)[0]
            if fast.size:
                Wl = np.array(arena.walls, float)
                a, b = Wl[:, :2], Wl[:, 2:]
                p0, p1 = prev[fast][:, None, :], pos[fast][:, None, :]
                d1, d2 = p1 - p0, (b - a)[None]
                den = d1[..., 0] * d2[..., 1] - d1[..., 1] * d2[..., 0]
                ap = a[None] - p0
                with np.errstate(divide="ignore", invalid="ignore"):
                    t = (ap[..., 0] * d2[..., 1] - ap[..., 1] * d2[..., 0]) / den
                    u = (ap[..., 0] * d1[..., 1] - ap[..., 1] * d1[..., 0]) / den
                crossed = ((np.abs(den) > 1e-9) & (t >= 0) & (t <= 1) & (u >= 0) & (u <= 1)).any(1)
                if crossed.any():
                    pos[fast[crossed]] = prev[fast[crossed]]       # stop it at the wall
        inv = 1.0 / dt
        vel[:] = (pos - prev) * inv           # velocity from the fluid solve only...
        hit, nrm = arena.push_np(pos, self.R)  # ...so being pushed out of a wall adds no speed
        if hit.any():
            vn = (vel * nrm).sum(1)
            into = hit & (vn < 0)
            vel[into] -= 1.1 * vn[into, None] * nrm[into]
            tx, ty = -nrm[:, 1], nrm[:, 0]
            vt = vel[:, 0] * tx + vel[:, 1] * ty
            f = np.where(hit, vt * (1 - self.WALL_DAMP), 0.0)
            vel[:, 0] -= f * tx
            vel[:, 1] -= f * ty
        sp = np.sqrt((vel * vel).sum(1))
        over = sp > self.VMAX
        if over.any():
            vel[over] *= (self.VMAX / sp[over])[:, None]
        R = self.R
        for ball in balls:
            cx, cy = ball.centre()
            rr = ball.mean_radius() + R
            d = pos - (cx, cy)
            d2 = (d * d).sum(1)
            m = d2 < rr * rr
            if m.any():
                dm = np.maximum(np.sqrt(d2[m]), 1e-6)
                u = d[m] / dm[:, None]
                pos[m] = (cx, cy) + u * rr
                vn = (vel[m] * u).sum(1)
                adj = np.where(vn < 0, -1.2 * vn, 0.0)
                vel[m] += adj[:, None] * u
        for body in bodies:
            if body.sdf is not None:
                self._sdf_collide(body, pos, vel, R)
                continue
            bv = np.array(body.verts())
            dc = pos - (body.x, body.y)
            near = np.nonzero((dc * dc).sum(1) < (body.rad + R) ** 2)[0]
            if near.size == 0:
                continue
            P = pos[near]
            x0, y0 = bv[:, 0], bv[:, 1]
            e = np.roll(bv, -1, axis=0) - bv
            ln = np.maximum(np.hypot(e[:, 0], e[:, 1]), 1e-9)
            nx, ny = e[:, 1] / ln, -e[:, 0] / ln
            D = (P[:, 0:1] - x0) * nx + (P[:, 1:2] - y0) * ny
            inside = (D <= R).all(1)
            if not inside.any():
                continue
            sel = near[inside]
            pen = R - D[inside]
            kmin = np.argmin(pen, axis=1)
            depth = pen[np.arange(len(kmin)), kmin]
            bn = np.stack([nx[kmin], ny[kmin]], 1)
            pos[sel] += bn * depth[:, None]
            vn = (vel[sel] * bn).sum(1)
            adj = np.where(vn < 0, -1.1 * vn, 0.0)
            vel[sel] += adj[:, None] * bn

    CELL = 3.0           # px per cell of the rendered water: bigger = chunkier and faster

    def _sdf_collide(self, body, pos, vel, R):
        sd = body.sdf
        dc = pos - (body.x, body.y)
        near = np.nonzero((dc * dc).sum(1) < (body.rad + R + 6) ** 2)[0]
        if near.size == 0:
            return
        D, GX, GY = sd["np"]
        c, s_ = body._c, body._s
        dx, dy = dc[near, 0], dc[near, 1]
        gx = ((c * dx + s_ * dy) - sd["ox"]) / sd["cell"]
        gy = ((-s_ * dx + c * dy) - sd["oy"]) / sd["cell"]
        ok = (gx >= 0) & (gy >= 0) & (gx < sd["w"] - 1) & (gy < sd["h"] - 1)
        if not ok.any():
            return
        near, gx, gy = near[ok], gx[ok], gy[ok]
        ix, iy = gx.astype(int), gy.astype(int)
        fx, fy = gx - ix, gy - iy
        w00, w10, w01, w11 = (1 - fx) * (1 - fy), fx * (1 - fy), (1 - fx) * fy, fx * fy

        def bil(A):
            return A[iy, ix] * w00 + A[iy, ix + 1] * w10 + A[iy + 1, ix] * w01 + A[iy + 1, ix + 1] * w11
        d, lgx, lgy = bil(D), bil(GX), bil(GY)
        hit = d < R
        if not hit.any():
            return
        sel, d, lgx, lgy = near[hit], d[hit], lgx[hit], lgy[hit]
        nn = np.maximum(np.hypot(lgx, lgy), 1e-9)
        lgx, lgy = lgx / nn, lgy / nn
        nx, ny = c * lgx - s_ * lgy, s_ * lgx + c * lgy
        push = R - d
        pos[sel, 0] += nx * push
        pos[sel, 1] += ny * push
        vn = vel[sel, 0] * nx + vel[sel, 1] * ny
        adj = np.where(vn < 0, -1.1 * vn, 0.0)
        vel[sel, 0] += adj * nx
        vel[sel, 1] += adj * ny

    def render(self, s=None):
        """Blobby alpha mask of the fluid: (a8 bytes, stride, w, h, x0, y0, scale) or None."""
        n = len(self.pos)
        if n == 0:
            return None
        s = s or self.CELL
        pad = 14.0
        x0, y0 = self.pos[:, 0].min() - pad, self.pos[:, 1].min() - pad
        x1, y1 = self.pos[:, 0].max() + pad, self.pos[:, 1].max() + pad
        s = max(s, math.sqrt((x1 - x0) * (y1 - y0) / 90000.0))
        w, h = int((x1 - x0) / s) + 2, int((y1 - y0) / s) + 2
        gx, gy = (self.pos[:, 0] - x0) / s, (self.pos[:, 1] - y0) / s
        ix, iy = gx.astype(int), gy.astype(int)
        fx, fy = gx - ix, gy - iy
        f = np.zeros(w * h)
        for ox, oy, wt in ((0, 0, (1 - fx) * (1 - fy)), (1, 0, fx * (1 - fy)),
                           (0, 1, (1 - fx) * fy), (1, 1, fx * fy)):
            f += np.bincount((iy + oy) * w + ix + ox, wt, w * h)
        f = f.reshape(h, w) * (self.SPACING ** 2 / (s * s))      # ~1 inside the body of water
        for _ in range(3):
            q = np.pad(f, 1)
            f = (q[:-2, :-2] + q[:-2, 1:-1] + q[:-2, 2:] + q[1:-1, :-2] + q[1:-1, 1:-1] + q[1:-1, 2:]
                 + q[2:, :-2] + q[2:, 1:-1] + q[2:, 2:]) / 9
        # hard cutoff on a coarse grid: low resolution, but perfectly sharp (drawn with nearest-neighbour scaling)
        a = f > 0.30
        stride = (w + 3) // 4 * 4
        out = np.zeros((h, stride), np.uint8)
        out[:, :w] = a * np.uint8(255)
        return out.tobytes(), stride, w, h, x0, y0, s


Liquid = LiquidNP if np is not None else LiquidPy


# ------------------------------------------------------------------- snow ---

class Snow:
    """Layered snowfall: big flakes are near and fall faster, small ones are far, slow and faint.
    Each drifts on its own sway; landed flakes rest for a while, then melt."""
    TARGET = 260

    def __init__(self):
        # [x, y, vx, vy, size, phase, rest_time, rest_limit, sway_freq]
        self.f = []
        self.on = False
        self._was_on = False

    def _new(self, arena, y=None):
        r = random.choice(arena.rects)
        size = 1.1 + 3.9 * random.random() ** 1.9
        return [random.uniform(r[0], r[2]), (r[1] - 8) if y is None else y, 0.0,
                22 + size * 17 + random.uniform(-6, 8), size, random.uniform(0, 6.28),
                0.0, random.uniform(3, 12), random.uniform(0.5, 1.6)]

    def step(self, dt, arena, g, t):
        if self.on and not self._was_on:        # just switched on: start with a full sky
            for _ in range(self.TARGET):
                r = random.choice(arena.rects)
                self.f.append(self._new(arena, y=random.uniform(r[1], r[3] - 40)))
        self._was_on = self.on
        flying = sum(1 for f in self.f if f[6] == 0)
        if self.on:
            for _ in range(min(3, max(0, self.TARGET - flying))):
                self.f.append(self._new(arena))
        keep = []
        floor_y = arena.bounds()[3] + 50
        for f in self.f:
            if f[6] > 0:
                f[6] += dt
                if f[6] < f[7]:
                    keep.append(f)
                continue
            sway = math.sin(t * f[8] + f[5]) * (10 + f[4] * 5) + math.sin(t * 0.7 * f[8] + f[5] * 2.3) * 8
            f[0] += (sway + g[0] * 0.06) * dt
            f[1] += f[3] * dt
            hit = arena.push(f[0], f[1], f[4])
            if hit:
                f[0], f[1] = hit[0], hit[1]
                if hit[3] < -0.5:
                    f[6] = 0.001         # landed on something: rests, then melts
            if f[1] < floor_y:
                keep.append(f)
        self.f = keep


# --------------------------------------------------------------- confetti ---

class Confetti:
    """Light paper pieces: they flutter down, tumble, land and fade."""
    CAP = 700

    def __init__(self):
        self.p = []     # [x, y, vx, vy, rot, vrot, w, h, age, life, colour]

    def _piece(self, x, y, vx, vy):
        return [x, y, vx, vy, random.uniform(0, 6.28), random.uniform(-9, 9),
                random.uniform(5, 11), random.uniform(3, 6), 0.0, random.uniform(5, 9), random.randrange(4)]

    def burst(self, x, y, n=70):
        for _ in range(n):
            a, sp = random.uniform(0, 6.2832), random.uniform(250, 1100)
            self.p.append(self._piece(x, y, math.cos(a) * sp, math.sin(a) * sp - 250))
        del self.p[:max(0, len(self.p) - self.CAP)]

    def emit(self, x, y, n=3):
        for _ in range(n):
            self.p.append(self._piece(x + random.uniform(-8, 8), y + random.uniform(-8, 8),
                                      random.uniform(-160, 160), random.uniform(-260, 60)))
        del self.p[:max(0, len(self.p) - self.CAP)]

    def collide(self, balls, bodies):
        """Paper bounces off soft balls and rigid bodies (pixel-perfect ones included)."""
        if not self.p:
            return
        R = 3.0
        discs = []
        for b in balls:
            cx, cy = b.centre()
            discs.append((cx, cy, b.mean_radius() + R, b))
        for c in self.p:
            x, y = c[0], c[1]
            for cx, cy, rr, b in discs:
                dx, dy = x - cx, y - cy
                if dx * dx + dy * dy < rr * rr:
                    d = math.sqrt(dx * dx + dy * dy) or 1e-6
                    nx, ny = dx / d, dy / d
                    c[0], c[1] = cx + nx * rr, cy + ny * rr
                    x, y = c[0], c[1]
                    vn = (c[2] - b.vx[b.N]) * nx + (c[3] - b.vy[b.N]) * ny      # relative to the ball's centre node
                    if vn < 0:
                        c[2] -= 1.5 * vn * nx
                        c[3] -= 1.5 * vn * ny
                    c[5] += random.uniform(-4, 4)
            for body in bodies:
                if (x - body.x) ** 2 + (y - body.y) ** 2 > (body.rad + R + 4) ** 2:
                    continue
                if body.sdf is not None:
                    q = body.sdf_query(x, y)
                    if q is None or q[0] >= R:
                        continue
                    nx, ny, depth = q[1], q[2], R - q[0]
                else:
                    r_ = _poly_push(body, x, y, R)
                    if r_ is None:
                        continue
                    nx, ny, depth = r_
                c[0] += nx * depth
                c[1] += ny * depth
                x, y = c[0], c[1]
                vn = (c[2] - body.vx) * nx + (c[3] - body.vy) * ny
                if vn < 0:
                    c[2] -= 1.4 * vn * nx
                    c[3] -= 1.4 * vn * ny
                c[5] += random.uniform(-4, 4)

    def step(self, dt, arena, g):
        keep = []
        for c in self.p:
            c[8] += dt
            if c[8] > c[9]:
                continue
            c[3] += g[1] * 0.3 * dt
            c[2] += g[0] * 0.3 * dt
            k = max(0.0, 1 - 1.6 * dt)
            c[2] *= k
            c[3] *= k
            c[0] += c[2] * dt
            c[1] += c[3] * dt
            c[4] += c[5] * dt
            hit = arena.push(c[0], c[1], 3.0)
            if hit:
                c[0], c[1] = hit[0], hit[1]
                vn = c[2] * hit[2] + c[3] * hit[3]
                if vn < 0:
                    c[2] -= 1.2 * vn * hit[2]
                    c[3] -= 1.2 * vn * hit[3]
                c[2] *= 0.7
                c[5] *= 0.8
            keep.append(c)
        self.p = keep


# ------------------------------------------------------------------ world ---

class World:
    def __init__(self, arena):
        self.arena = arena
        self.balls = []
        self.bodies = []
        self.liquid = Liquid()
        self.snow = Snow()
        self.gravity = 2400.0
        self.g_dir = (0.0, 1.0)
        self.wind = 0.0                 # sideways acceleration on everything (px/s^2)
        self.attractors = []            # planets: (x, y, strength)
        self.magnet = None              # (x, y) while the magnet tool is held
        self.confetti = Confetti()
        self.t = 0.0

    PLANET_GM = 1.4e8
    MAGNET_GM = 4.0e8

    @property
    def g(self):
        return (self.g_dir[0] * self.gravity + self.wind, self.g_dir[1] * self.gravity)

    def _sources(self):
        src = [(x, y, gm, 80.0) for x, y, gm in self.attractors]
        if self.magnet:
            src.append((self.magnet[0], self.magnet[1], self.MAGNET_GM, 120.0))
        return src

    def pull(self, x, y, src=None):
        ax = ay = 0.0
        for px, py, gm, soft in (src if src is not None else self._sources()):
            dx, dy = px - x, py - y
            d2 = dx * dx + dy * dy + soft * soft
            k = gm / (d2 * math.sqrt(d2))
            ax += dx * k
            ay += dy * k
        return ax, ay

    def _apply_attractors(self, dt):
        src = self._sources()
        if not src:
            return
        for b in self.balls:
            for i in range(b.N + 1):
                ax, ay = self.pull(b.px[i], b.py[i], src)
                b.vx[i] += ax * dt
                b.vy[i] += ay * dt
        for r in self.bodies:
            ax, ay = self.pull(r.x, r.y, src)
            r.vx += ax * dt
            r.vy += ay * dt
        for c in self.confetti.p:
            ax, ay = self.pull(c[0], c[1], src)
            c[2] += ax * dt
            c[3] += ay * dt
        liq = self.liquid
        if np is not None and isinstance(liq, LiquidNP) and len(liq.pos):
            for px, py, gm, soft in src:
                d = np.array([px, py]) - liq.pos
                d2 = (d * d).sum(1) + soft * soft
                liq.vel += d * (gm / (d2 * np.sqrt(d2)))[:, None] * dt
        for f in self.snow.f:
            if f[6] == 0:
                ax, ay = self.pull(f[0], f[1], src)
                f[0] += ax * dt * dt * 6
                f[1] += ay * dt * dt * 6

    def add_ball(self, blob):
        """Add a soft ball, nudging it clear of any ball it would be dropped inside of."""
        for _ in range(16):
            cx, cy = blob.centre()
            if not any(math.hypot(cx - o.centre()[0], cy - o.centre()[1]) < 0.9 * (blob.r + o.r) for o in self.balls):
                break
            dy = -blob.r * 0.7
            for i in range(blob.N + 1):
                blob.py[i] += dy
        self.balls.append(blob)
        return blob

    def erase_at(self, x, y, r=28.0):
        """The eraser: delete whatever is under a brush of radius r. Returns how many things went."""
        n = 0
        for o in list(self.balls):
            cx, cy = o.centre()
            if math.hypot(x - cx, y - cy) < o.r * 1.15 + r * 0.5:
                self.balls.remove(o)
                n += 1
        for o in list(self.bodies):
            if any(o.contains(x + dx, y + dy) for dx, dy in ((0, 0), (r * .7, 0), (-r * .7, 0), (0, r * .7), (0, -r * .7))):
                self.bodies.remove(o)
                n += 1
        for i, (ax, ay, _gm) in reversed(list(enumerate(self.attractors))):
            if math.hypot(x - ax, y - ay) < 40 + r * 0.6:
                self.attractors.pop(i)
                self.arena.remove_peg_near(ax, ay, 2.0)
                n += 1
        while self.arena.remove_peg_near(x, y, r) is not None:        # any peg the brush touches
            n += 1
        while True:
            i = self.arena.wall_near(x, y, r * 0.8)
            if i is None:
                break
            self.arena.walls.pop(i)
            n += 1
        liq = self.liquid
        if np is not None and isinstance(liq, LiquidNP) and len(liq.pos):
            keep = ((liq.pos - (x, y)) ** 2).sum(1) > (r * 1.2) ** 2
            n += int((~keep).sum())
            liq.pos, liq.vel = liq.pos[keep], liq.vel[keep]
        elif hasattr(liq, "p"):
            before = len(liq.p)
            liq.p[:] = [q for q in liq.p if (q[0] - x) ** 2 + (q[1] - y) ** 2 > (r * 1.2) ** 2]
            n += before - len(liq.p)
        self.confetti.p[:] = [c for c in self.confetti.p if (c[0] - x) ** 2 + (c[1] - y) ** 2 > (r * 1.2) ** 2]
        self.snow.f[:] = [f for f in self.snow.f if (f[0] - x) ** 2 + (f[1] - y) ** 2 > (r * 1.2) ** 2]
        return n

    def objects(self):
        return self.bodies + self.balls     # draw / hit order (last = top)

    def step(self, dt):
        self.t += dt
        g = self.g
        a = self.arena
        self._apply_attractors(dt)
        self.confetti.step(dt, a, g)
        self.confetti.collide(self.balls, self.bodies)
        steps = max(1, min(12, int(round(dt * 480))))
        h = dt / steps
        for _ in range(steps):                  # contacts run inside the sub-steps so a fast ball can't tunnel
            for b in self.balls:                # through a squashed one
                b.substep(h, a, g)
            for i, b in enumerate(self.balls):
                for c in self.balls[i + 1:]:
                    ball_vs_ball(b, c)
                for r in self.bodies:
                    ball_vs_rigid(b, r)
        rsteps = 2
        rh = dt / rsteps
        for _ in range(rsteps):
            for r in self.bodies:
                r.integrate(rh, g)
            for _ in range(2):
                for r in self.bodies:
                    rigid_vs_arena(r, a)
                for i, r in enumerate(self.bodies):
                    for s in self.bodies[i + 1:]:
                        rigid_vs_rigid(r, s)
        x0, y0, x1, y1 = a.bounds()
        for r in self.bodies:                   # safety net: never let a diverged body poison the world
            if not (math.isfinite(r.x) and math.isfinite(r.y) and math.isfinite(r.a)) \
                    or not (x0 - 400 < r.x < x1 + 400 and y0 - 800 < r.y < y1 + 400):
                r.x, r.y, r.a = (x0 + x1) / 2, y0 + 80, 0.0
                r.vx = r.vy = r.w = 0.0
                r.refresh()
        self.liquid.step(dt, a, g, self.balls, self.bodies)
        self.snow.step(dt, a, g, self.t)

    def explode(self):
        for o in self.objects():
            o.kick(random.uniform(-2500, 2500), random.uniform(-3500, -500))
        self.liquid.kick(900, 1500)

    def clear(self):
        self.balls.clear()
        self.bodies.clear()
        self.liquid.clear()
        self.snow.f.clear()
        self.snow.on = False
        self.confetti.p.clear()
        self.attractors.clear()
        self.arena.pegs.clear()
        self.arena._regrid()
        self.magnet = None
        self.wind = 0.0

    def remove(self, o):
        for lst in (self.balls, self.bodies):
            if o in lst:
                lst.remove(o)

    def pick(self, x, y):
        for o in reversed(self.objects()):
            if o.contains(x, y):
                return o
        return None

    def count(self):
        return len(self.balls), len(self.bodies), len(self.liquid), len(self.snow.f)
