/* The inner loops of the pictures: the depth buffer (core/zbuffer.py), the 3D view (ui/assembly_view.py) and the
 * simulated photograph (core/studio.py). Every function does what the numpy code of the same name there does, with
 * the same formulas, so the pictures are the same - only sooner. That code is still the reference: it is what runs
 * where this library is not, and tests/test_native.py compares the two.
 *
 * Plain C99, no libraries, no global state. Every function works on a band of rows (or a run of items) of its own:
 * native/__init__.py shares the bands out over the processors. */

#include <math.h>
#include <stddef.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>

#ifdef _WIN32
#define API __declspec(dllexport)
#else
#define API __attribute__((visibility("default")))
#endif
#if defined(_MSC_VER)
#define INLINE static __forceinline
#else
#define INLINE static inline __attribute__((always_inline))
#endif

#define EMPTY 0xFFFFFFFFFFFFFFFFULL
#define INDEX_BITS 24
#define INDEX_MASK 0xFFFFFFULL
#define FAR_MM 2.0e6
#define STEPS 64.0

/* ---- small things ------------------------------------------------------------------------------------------- */
INLINE double dmin(double a, double b) { return a < b ? a : b; }
INLINE double dmax(double a, double b) { return a > b ? a : b; }
INLINE float fminf_(float a, float b) { return a < b ? a : b; }
INLINE float fmaxf_(float a, float b) { return a > b ? a : b; }
INLINE float clipf(float v, float lo, float hi) { return v < lo ? lo : v > hi ? hi : v; }
INLINE int64_t clipi(int64_t v, int64_t lo, int64_t hi) { return v < lo ? lo : v > hi ? hi : v; }

/* ceil(v - 0.5), kept between 0 and n; what is not a number becomes 0 */
INLINE int32_t row_of(double v, int32_t n) {
    v -= 0.5;
    if (!(v > 0.0)) return 0;
    if (v >= (double)n) return n;
    int32_t i = (int32_t)v;
    return i + ((double)i < v);
}

INLINE int64_t floor_i(double v) {
    int64_t i = (int64_t)v;
    return i - ((double)i > v);
}

INLINE int64_t floor_f(float v) {
    int64_t i = (int64_t)v;
    return i - ((float)i > v);
}

INLINE double depth_of(uint64_t key) { return (double)(int64_t)(key >> INDEX_BITS) / STEPS - FAR_MM; }

INLINE void unit3(float *v) {
    float n = sqrtf(v[0] * v[0] + v[1] * v[1] + v[2] * v[2]);
    n = fmaxf_(n, 1e-9f);
    v[0] /= n, v[1] /= n, v[2] /= n;
}

/* ---- the depth buffer --------------------------------------------------------------------------------------- */
typedef struct {
    double x0, y0, x1, y1, s0, s1, s2, zx, zy, z0;
    int32_t top, end;
} Tri;

/* Can it have the middle of a pixel in it? */
INLINE int has_pixels(const double *p, int32_t w, int32_t top, int32_t end) {
    double x0 = dmin(dmin(p[0], p[3]), p[6]), x1 = dmax(dmax(p[0], p[3]), p[6]);
    double y0 = dmin(dmin(p[1], p[4]), p[7]), y1 = dmax(dmax(p[1], p[4]), p[7]);
    if (!(x1 > 0 && x0 < w && y1 > top && y0 < end)) return 0;
    return row_of(x1, w) > row_of(x0, w) && row_of(y1, end) > row_of(y0, end);
}

/* A triangle (x, y in pixels, z in mm) ready to be drawn row by row, as far as it is between the rows `top` and `end`. */
INLINE int tri_ready(Tri *t, const double *p, double bias, int32_t w, int32_t top, int32_t end) {
    const double *a = p, *b = p + 3, *c = p + 6, *s;
    /* corners from the top of the picture to the bottom, equal ones in the order they came */
    if (b[1] < a[1]) s = a, a = b, b = s;
    if (c[1] < b[1]) {
        s = b, b = c, c = s;
        if (b[1] < a[1]) s = a, a = b, b = s;
    }
    t->top = row_of(a[1], end);
    t->end = row_of(c[1], end);
    if (t->top < top) t->top = top;
    if (t->end <= t->top) return 0;
    double ax = b[0] - a[0], ay = b[1] - a[1], az = b[2] - a[2], bx = c[0] - a[0], by = c[1] - a[1], bz = c[2] - a[2];
    double det = ax * by - ay * bx;
    if (!(fabs(det) > 1e-9)) return 0;
    if (!(dmax(dmax(a[0], b[0]), c[0]) > 0 && dmin(dmin(a[0], b[0]), c[0]) < w)) return 0;
    t->zx = (az * by - bz * ay) / det;
    t->zy = (bz * ax - az * bx) / det;
    t->z0 = a[2] + bias + FAR_MM;
    t->x0 = a[0], t->y0 = a[1], t->x1 = b[0], t->y1 = b[1];
    t->s0 = bx / by;
    t->s1 = ax / ay;
    t->s2 = (c[0] - b[0]) / (c[1] - b[1]);
    return 1;
}

/* The pixels of one row that are in the triangle, and the depth at the first of them. */
INLINE int tri_row(const Tri *t, int32_t y, int32_t w, int32_t *left, int32_t *right, double *z) {
    double yc = y + 0.5;
    double far_ = t->x0 + (yc - t->y0) * t->s0;
    double near_ = yc >= t->y1 ? t->x1 + (yc - t->y1) * t->s2 : t->x0 + (yc - t->y0) * t->s1;
    *left = row_of(dmin(far_, near_), w);
    *right = row_of(dmax(far_, near_), w);
    if (*right <= *left) return 0;
    *z = t->z0 + (*left + 0.5 - t->x0) * t->zx + (yc - t->y0) * t->zy;
    return 1;
}

INLINE void draw_key(uint64_t *buffer, int32_t w, const Tri *t, uint64_t number) {
    for (int32_t y = t->top; y < t->end; y++) {
        int32_t left, right;
        double z;
        if (!tri_row(t, y, w, &left, &right, &z)) continue;
        uint64_t *at = buffer + (size_t)y * w + left;
        int32_t n = right - left;
        for (int32_t k = 0; k < n; k++) {
            double d = (z + k * t->zx) * STEPS;
            uint64_t key = ((uint64_t)(int64_t)(d > 0.0 ? d : 0.0) << INDEX_BITS) | number;
            if (key < at[k]) at[k] = key;
        }
    }
}

/* zbuffer.fill for the rows top … end. */
API void rrs_fill(uint64_t *buffer, int32_t w, int32_t top, int32_t end, const double *tri, int64_t n, int64_t first, const double *bias) {
    Tri t;
    for (int64_t i = 0; i < n; i++) {
        const double *p = tri + 9 * i;
        if (!has_pixels(p, w, top, end)) continue;
        if (tri_ready(&t, p, bias ? bias[i] : 0.0, w, top, end)) draw_key(buffer, w, &t, (uint64_t)(first + i));
    }
}

/* ---- the 3D view -------------------------------------------------------------------------------------------- */
typedef struct {
    const float *tri, *normals, *bent;
    const int64_t *bent_row;
    const double *length, *edges, *edge_normals, *edge_length;
    int64_t count, n_edges, first;
    double off[3], bias;
    float rgb[3], shine, metal;
    int32_t cull, mesh, lines, chosen, skip;
} Item;

typedef struct {
    double r[3], u[3], d[3], light[3], target[3];
    double zoom, cx, cy;
    int32_t width, height, busy;
} Camera;

typedef struct {
    float turn[9], move[3]; /* a corner of the item → x, y on the screen and the depth */
} View;

static View view_of(const Item *item, const Camera *c) {
    View v;
    double turn[9];
    for (int i = 0; i < 3; i++) {
        turn[3 * i] = c->r[i] * c->zoom;
        turn[3 * i + 1] = -c->u[i] * c->zoom;
        turn[3 * i + 2] = c->d[i];
    }
    for (int j = 0; j < 3; j++) {
        double m = 0;
        for (int i = 0; i < 3; i++) m += (item->off[i] - c->target[i]) * turn[3 * i + j];
        v.move[j] = (float)(m + (j == 0 ? c->cx : j == 1 ? c->cy : 0.0));
    }
    for (int i = 0; i < 9; i++) v.turn[i] = (float)turn[i];
    return v;
}

INLINE void to_screen(const View *v, const float *t, float *out) {
    for (int c = 0; c < 9; c += 3)
        for (int j = 0; j < 3; j++) out[c + j] = t[c] * v->turn[j] + t[c + 1] * v->turn[3 + j] + t[c + 2] * v->turn[6 + j] + v->move[j];
}

typedef struct {
    float xyz[9];
    int32_t number;
} Seen;

/* Some triangles of one item, a piece of work: `n` of them can be seen, they stand in the list from `at` on. */
typedef struct {
    int64_t item, from, to, at, n;
    float low, high;
} Run;

/* The triangles of the runs from … to that can be seen: turned to the screen, into the list `seen`. */
API void rrs_view_gather(const Item *items, const Camera *c, Run *runs, int64_t from, int64_t to, Seen *seen) {
    const float d[3] = {(float)c->d[0], (float)c->d[1], (float)c->d[2]};
    const float w = (float)c->width, h = (float)c->height;
    int64_t last = -1;
    View v;
    memset(&v, 0, sizeof v);
    for (int64_t r = from; r < to; r++) {
        Run *run = runs + r;
        const Item *item = items + run->item;
        Seen *out = seen + run->at;
        float lo = 1e30f, hi = -1e30f;
        int64_t n = 0;
        run->n = 0;
        if (item->skip) continue;
        if (last != run->item) v = view_of(item, c), last = run->item;
        const int sift = c->busy && item->mesh && item->count > 2000 && item->length; /* turning: nothing smaller than a pixel */
        for (int64_t i = run->from; i < run->to; i++) {
            const float *m = item->normals + 3 * i;
            if (item->cull && !(m[0] * d[0] + m[1] * d[1] + m[2] * d[2] < -1e-6f)) continue;
            if (sift && !(item->length[i] * c->zoom > 1.0)) continue;
            float *p = out[n].xyz;
            to_screen(&v, item->tri + 9 * i, p);
            const float x0 = fminf_(fminf_(p[0], p[3]), p[6]), x1 = fmaxf_(fmaxf_(p[0], p[3]), p[6]);
            const float y0 = fminf_(fminf_(p[1], p[4]), p[7]), y1 = fmaxf_(fmaxf_(p[1], p[4]), p[7]);
            if (!(x1 > 0 && x0 < w && y1 > 0 && y0 < h)) continue;
            if (row_of(x1, c->width) <= row_of(x0, c->width) || row_of(y1, c->height) <= row_of(y0, c->height)) continue;
            out[n].number = (int32_t)(item->first + i);
            lo = fminf_(lo, y0), hi = fmaxf_(hi, y1);
            n++;
        }
        run->n = n, run->low = lo, run->high = hi;
    }
}

/* … and drawn: the rows top … end of the buffer, which is empty before, or what is `under` it. */
API void rrs_view_draw(uint64_t *buffer, const uint64_t *under, int32_t w, int32_t top, int32_t end, const Item *items, const Run *runs, int64_t n_runs,
                       const Seen *seen) {
    Tri t;
    double p[9];
    const size_t size = (size_t)(end - top) * w * sizeof(uint64_t);
    if (under) memcpy(buffer + (size_t)top * w, under + (size_t)top * w, size);
    else memset(buffer + (size_t)top * w, 0xFF, size);
    for (int64_t r = 0; r < n_runs; r++) {
        const Run *run = runs + r;
        if (!run->n || !(run->high > top && run->low < end)) continue;
        const double bias = items[run->item].bias;
        for (int64_t i = run->at; i < run->at + run->n; i++) {
            const float *s = seen[i].xyz;
            const float y0 = fminf_(fminf_(s[1], s[4]), s[7]), y1 = fmaxf_(fmaxf_(s[1], s[4]), s[7]);
            if (!(y1 > top && y0 < end)) continue;
            for (int k = 0; k < 9; k++) p[k] = s[k];
            if (tri_ready(&t, p, bias, w, top, end)) draw_key(buffer, w, &t, (uint64_t)seen[i].number);
        }
    }
}

/* surface.shade: the colour of a surface with this normal, 0 … 255 */
typedef struct {
    float to_light[3], to_eye[3], fill[3], half[3];
} Lamp;

static Lamp lamp_of(const Camera *c) {
    Lamp l;
    float n = 0;
    for (int i = 0; i < 3; i++) {
        l.to_light[i] = -(float)c->light[i];
        l.to_eye[i] = -(float)c->d[i];
        l.fill[i] = l.to_eye[i] * 0.8f - l.to_light[i] * 0.6f;
        l.half[i] = l.to_light[i] + l.to_eye[i];
        n += l.half[i] * l.half[i];
    }
    n = sqrtf(n);
    for (int i = 0; i < 3; i++) l.half[i] /= n;
    return l;
}

INLINE float dot3(const float *a, const float *b) { return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]; }

INLINE uint32_t shade(const float *n, const float *rgb, float shine, float metal, const Lamp *l) {
    float key = clipf(dot3(n, l->to_light), 0, 1), fill = clipf(dot3(n, l->fill), 0, 1);
    float level = 0.50f + 0.11f * n[2] + 0.46f * key + 0.12f * fill;
    float x = clipf(dot3(n, l->half), 0, 1);
    float x4 = x * x * x * x, x8 = x4 * x4;
    float glint = shine * (x8 * x8 * x8 * x4) * 0.75f;
    if (metal > 0) {
        float z = 2 * dot3(n, l->to_eye) * n[2] - l->to_eye[2];
        float q = z / 0.13f;
        float sky = (z > 0 ? 0.72f + 0.42f * z : 0.62f + 0.35f * z) - 0.40f * expf(-q * q);
        level = level * (1 - metal) + sky * metal;
    }
    uint32_t out = 0xFF;
    for (int i = 0; i < 3; i++) out = out << 8 | (uint32_t)clipf(rgb[i] * level + 255.0f * glint, 0, 255);
    return out;
}

INLINE const Item *item_of(const Item *items, int64_t n, int64_t number, int64_t *at) {
    int64_t lo = 0, hi = n - 1;
    while (lo < hi) {
        int64_t mid = (lo + hi + 1) / 2;
        if (items[mid].first <= number) lo = mid;
        else hi = mid - 1;
    }
    *at = lo;
    return items + lo;
}

/* The colour of every pixel of the rows top … end, and the item that is seen there (-1: none). What is `behind` another
 * layer is left out. */
API void rrs_view_shade(const Item *items, int64_t n_items, const Camera *c, const uint64_t *buffer, const uint64_t *behind, uint32_t *argb,
                        int32_t *who, int32_t top, int32_t end) {
    const Lamp lamp = lamp_of(c);
    const float d[3] = {(float)c->d[0], (float)c->d[1], (float)c->d[2]};
    const int32_t w = c->width;
    int64_t last = -1, at = -1;
    const Item *item = 0;
    View v;
    int bent = 0;
    uint32_t colour = 0;
    float p[9], n[9], ax = 0, ay = 0, bx = 0, by = 0, det = 1;
    memset(&v, 0, sizeof v);
    for (int32_t y = top; y < end; y++) {
        for (int32_t x = 0; x < w; x++) {
            size_t i = (size_t)y * w + x;
            uint64_t key = buffer[i];
            if (key == EMPTY) {
                argb[i] = 0, who[i] = -1;
                continue;
            }
            int64_t number = (int64_t)(key & INDEX_MASK);
            if (number != last) {
                if (!item || number < item->first || number >= item->first + item->count) {
                    item = item_of(items, n_items, number, &at);
                    v = view_of(item, c);
                }
                last = number;
                int64_t k = number - item->first;
                const float *m = item->normals + 3 * k;
                float sign = !item->cull && dot3(m, d) > 0 ? -1.0f : 1.0f; /* the inside of an open skin */
                int64_t row = item->bent_row ? item->bent_row[k] : -1;
                bent = row >= 0;
                if (bent) {
                    const float *b = item->bent + 9 * row;
                    for (int j = 0; j < 9; j++) n[j] = b[j] * sign;
                    to_screen(&v, item->tri + 9 * k, p);
                    ax = p[3] - p[0], ay = p[4] - p[1], bx = p[6] - p[0], by = p[7] - p[1];
                    det = ax * by - ay * bx;
                    if (fabsf(det) < 1e-6f) det = 1e-6f;
                } else {
                    float f[3] = {m[0] * sign, m[1] * sign, m[2] * sign};
                    colour = shade(f, item->rgb, item->shine, item->metal, &lamp);
                }
            }
            who[i] = (int32_t)at;
            if (behind && key >= behind[i]) {
                argb[i] = 0;
                continue;
            }
            if (bent) { /* round: the direction of the surface between the corners of its triangle */
                float qx = x + 0.5f - p[0], qy = y + 0.5f - p[1];
                float s = clipf((qx * by - qy * bx) / det, 0, 1), t = clipf((qy * ax - qx * ay) / det, 0, 1), o = 1 - s - t;
                float f[3] = {n[0] * o + n[3] * s + n[6] * t, n[1] * o + n[4] * s + n[7] * t, n[2] * o + n[5] * s + n[8] * t};
                unit3(f);
                argb[i] = shade(f, item->rgb, item->shine, item->metal, &lamp);
            } else
                argb[i] = colour;
        }
    }
}

/* Corners and gaps are darker (surface.hollows), in three rounds. First: the depth of every k-th pixel, with `pad` pixels
 * more on every side, for the rows top … end of the small picture. */
API void rrs_hollow_depth(const uint64_t *buffer, int32_t width, int32_t k, float *deep, int32_t w, int32_t h, int32_t pad, int32_t top, int32_t end) {
    const int32_t line = w + 2 * pad;
    for (int32_t y = top; y < end; y++) {
        float *out = deep + (size_t)(y + pad) * line + pad;
        const uint64_t *in = buffer + (size_t)y * k * width;
        for (int32_t x = 0; x < w; x++) out[x] = in[(size_t)x * k] == EMPTY ? 1e6f : (float)depth_of(in[(size_t)x * k]);
        for (int32_t x = 1; x <= pad; x++) out[-x] = out[0], out[w - 1 + x] = out[w - 1];
        if (y == 0)
            for (int32_t j = 1; j <= pad; j++) memcpy(out - pad - (ptrdiff_t)j * line, out - pad, line * sizeof(float));
        if (y == h - 1)
            for (int32_t j = 1; j <= pad; j++) memcpy(out - pad + (ptrdiff_t)j * line, out - pad, line * sizeof(float));
    }
}

/* … then how far each pixel lies behind the middle of two opposite neighbours, for `n` pairs of them (dx, dy) … */
API void rrs_hollow_sum(const float *deep, float *total, int32_t w, int32_t pad, const int32_t *steps, int32_t n, int32_t top, int32_t end) {
    const int32_t line = w + 2 * pad;
    for (int32_t y = top; y < end; y++) {
        const float *d = deep + (size_t)(y + pad) * line + pad;
        float *t = total + (size_t)y * w;
        for (int32_t x = 0; x < w; x++) t[x] = 0;
        for (int32_t s = 0; s < n; s++) {
            const ptrdiff_t by = (ptrdiff_t)steps[2 * s + 1] * line + steps[2 * s];
            const float *one = d + by, *two = d - by;
            for (int32_t x = 0; x < w; x++) {
                float a = d[x] - one[x], b = d[x] - two[x];
                a = a < -90.0f ? -90.0f : a, a = a > 90.0f ? 90.0f : a;
                b = b < -90.0f ? -90.0f : b, b = b > 90.0f ? 90.0f : b;
                float c = (a + b) / 90.0f;
                c = c < 0.0f ? 0.0f : c, c = c > 1.0f ? 1.0f : c;
                t[x] += c;
            }
        }
    }
}

INLINE uint32_t dim(uint32_t c, float f) {
    uint32_t r = (uint32_t)((c >> 16 & 255) * f), g = (uint32_t)((c >> 8 & 255) * f), b = (uint32_t)((c & 255) * f);
    return 0xFF000000u | r << 16 | g << 8 | b;
}

/* … and last the picture made darker by it. `n`: the pairs that were added up. */
API void rrs_hollow_dim(const float *total, int32_t w, int32_t h, int32_t n, int32_t k, uint32_t *argb, int32_t width, int32_t top, int32_t end) {
    for (int32_t y = top; y < end; y++) {
        const int32_t sy = (int32_t)clipi(y / k, 0, h - 1);
        const float *t = total + (size_t)sy * w, *up = sy ? t - w : t, *down = sy < h - 1 ? t + w : t;
        uint32_t *out = argb + (size_t)y * width;
        int32_t last = -1;
        float light = 1;
        for (int32_t x = 0; x < width; x++) {
            if (!out[x]) continue;
            const int32_t sx = (int32_t)clipi(x / k, 0, w - 1);
            if (sx != last) {
                last = sx;
                float dark = (up[sx] + down[sx] + t[sx ? sx - 1 : 0] + t[sx < w - 1 ? sx + 1 : sx] + 2 * t[sx]) / (6.0f * n);
                light = 1.0f - clipf((dark - 0.04f) * 0.75f, 0, 0.36f);
            }
            if (light < 0.985f) out[x] = dim(out[x], light);
        }
    }
}

typedef struct {
    const uint64_t *buffer, *behind;
    const int32_t *who;
    uint8_t *mark;
    int32_t w, h, thick, crease;
} Lines;

/* zbuffer.line_pixels: the pixels of a line that is seen are marked. */
static void walk(const Lines *l, const double *a, const double *b, int32_t whose) {
    const double d[3] = {b[0] - a[0], b[1] - a[1], b[2] - a[2]};
    double t0 = 0, t1 = 1;
    for (int axis = 0; axis < 2; axis++) { /* only the stretch of it that is in the picture */
        const double size = axis ? l->h : l->w;
        if (fabs(d[axis]) < 1e-9) {
            if (a[axis] < -2 || a[axis] > size + 2) return;
        } else {
            double u = (-2.0 - a[axis]) / d[axis], v = (size + 2.0 - a[axis]) / d[axis];
            t0 = dmax(t0, dmin(u, v)), t1 = dmin(t1, dmax(u, v));
        }
    }
    if (!(t1 > t0)) return;
    const int64_t n = (int64_t)ceil(dmax(fabs(d[0]), fabs(d[1])) * (t1 - t0)) + 2, last = (int64_t)l->w * l->h - 1;
    const int64_t beside[4] = {1, -1, l->w, -(int64_t)l->w};
    for (int64_t k = 0; k < n; k++) {
        const double t = t0 + (t1 - t0) * k / (double)(n - 1), z = a[2] + d[2] * t;
        for (int32_t i = 0; i < l->thick; i++)
            for (int32_t j = 0; j < l->thick; j++) {
                const int64_t x = floor_i(a[0] + d[0] * t + j - (l->thick - 1) / 2.0), y = floor_i(a[1] + d[1] * t + i - (l->thick - 1) / 2.0);
                if (x < 0 || x >= l->w || y < 0 || y >= l->h) continue;
                const int64_t at = y * l->w + x;
                if (l->mark[at]) continue;
                double most = depth_of(l->buffer[at]);
                int mine = l->who[at] == whose;
                if (l->crease) {
                    /* an edge lies on the brink of a face: it is seen when nothing at the pixel or right beside it is
                     * nearer, and its own part shows there */
                    if (l->buffer[at] == EMPTY) continue;
                    for (int s = 0; s < 4; s++) {
                        const int64_t q = clipi(at + beside[s], 0, last);
                        most = dmax(most, depth_of(l->buffer[q]));
                        mine |= l->who[q] == whose;
                    }
                    if (!mine || !(z < most + 0.6)) continue;
                } else if (!mine && !(z < most))
                    continue;
                if (l->behind && !(z < depth_of(l->behind[at]))) continue;
                l->mark[at] = 1;
            }
    }
}

/* The lines of the items which[from … to]: the sharp edges of the imported parts (`crease`; those longer than `least`
 * pixels), or the outlines of the boxes. */
API void rrs_view_lines(const Item *items, const Camera *c, const uint64_t *buffer, const uint64_t *behind, const int32_t *who, uint8_t *mark,
                        int32_t thick, int32_t crease, const int64_t *which, int64_t from, int64_t to, double least) {
    const Lines l = {buffer, behind, who, mark, c->width, c->height, thick, crease};
    for (int64_t k = from; k < to; k++) {
        const int64_t n = which[k];
        const Item *item = items + n;
        for (int64_t e = 0; e < item->n_edges; e++) {
            if (crease) {
                if (!(item->edge_length[e] * c->zoom > least)) continue;
                const double *m = item->edge_normals + 6 * e;
                if (item->cull && !(m[0] * c->d[0] + m[1] * c->d[1] + m[2] * c->d[2] < -1e-6)
                    && !(m[3] * c->d[0] + m[4] * c->d[1] + m[5] * c->d[2] < -1e-6))
                    continue;
            } else {
                const double *m = item->edge_normals + 3 * e;
                if (!(m[0] * c->d[0] + m[1] * c->d[1] + m[2] * c->d[2] < -1e-6)) continue;
            }
            double ends[2][3];
            for (int k = 0; k < 2; k++) {
                const double *p = item->edges + 6 * e + 3 * k;
                double x = 0, y = 0, z = 0;
                for (int i = 0; i < 3; i++) {
                    const double q = p[i] + item->off[i] - c->target[i];
                    x += q * c->r[i], y += q * c->u[i], z += q * c->d[i];
                }
                ends[k][0] = x * c->zoom + c->cx, ends[k][1] = c->cy - y * c->zoom, ends[k][2] = z;
            }
            walk(&l, ends[0], ends[1], (int32_t)n);
        }
    }
}

/* What was marked is drawn into the rows top … end - darker than what is there (colour 0), or in that colour - and the
 * marks are taken away. */
API void rrs_view_ink(uint32_t *argb, uint8_t *mark, int32_t w, uint32_t colour, int32_t top, int32_t end) {
    for (size_t i = (size_t)top * w; i < (size_t)end * w; i++) {
        if (!mark[i]) continue;
        mark[i] = 0;
        if (colour) {
            argb[i] = colour;
            continue;
        }
        uint32_t c = argb[i];
        argb[i] = dim(c, (c >> 16 & 255) + (c >> 8 & 255) + (c & 255) < 300 ? 0.45f : 0.42f);
    }
}

/* Every two by two pixels become one: the smooth edges of the picture at rest. The rows top … end of the small picture;
 * a last odd row or column counts double. */
API void rrs_view_half(const uint32_t *in, int32_t w, int32_t h, uint32_t *out, int32_t out_w, int32_t top, int32_t end) {
    for (int32_t y = top; y < end; y++) {
        const uint32_t *a = in + (size_t)clipi(2 * y, 0, h - 1) * w, *b = in + (size_t)clipi(2 * y + 1, 0, h - 1) * w;
        for (int32_t x = 0; x < out_w; x++) {
            const int32_t l = 2 * x < w ? 2 * x : w - 1, r = 2 * x + 1 < w ? 2 * x + 1 : w - 1;
            const uint32_t p[4] = {a[l], a[r], b[l], b[r]};
            uint32_t even = 0x00020002, odd = 0x00020002; /* two channels in one number */
            for (int i = 0; i < 4; i++) even += p[i] & 0x00FF00FF, odd += p[i] >> 8 & 0x00FF00FF;
            out[(size_t)y * out_w + x] = (even >> 2 & 0x00FF00FF) | (odd >> 2 & 0x00FF00FF) << 8;
        }
    }
}

/* ---- the simulated photograph (core/studio.py) ---------------------------------------------------------------- */
typedef struct {
    const double *tri, *flat;
    const int64_t *row;
    const float *bent;
    const int32_t *whose;
    const float *looks;      /* of each part: colour (3), roughness, metal, unevenness, zinc */
    const uint8_t *plates;   /* … is it chequered plate? */
    const uint64_t *buffer;
    float *spot, *normal, *turned, *depth, *light, *other, *known, *known_too;
    int32_t *owner;
    float *ground;           /* the floor, every second pixel: the light on it … */
    uint8_t *ground_kind;    /* … and what it is: 0 = a part or the wall, 1 = far off, 2 = near the parts */
    double eye[3], right[3], up[3], ahead[3], whole[3], mid[3];
    double focal, away, size, floor;
    float turn[9];
    int32_t w, h, plain;
} Shot;

typedef struct {
    float way[3], u[3], v[3], glow;
} Light;

INLINE void ray_at(const Shot *s, int32_t x, int32_t y, double *ray) {
    const double px = (x + 0.5 - s->w / 2.0) / s->focal, py = (s->h / 2.0 - y - 0.5) / s->focal;
    for (int i = 0; i < 3; i++) ray[i] = s->ahead[i] + px * s->right[i] + py * s->up[i];
}

INLINE double ddot(const double *a, const double *b) { return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]; }

/* The place and the direction of the surface at every pixel of the rows top … end. */
API void rrs_shot_surface(const Shot *s, int32_t top, int32_t end) {
    for (int32_t y = top; y < end; y++)
        for (int32_t x = 0; x < s->w; x++) {
            const size_t i = (size_t)y * s->w + x;
            const uint64_t key = s->buffer[i];
            if (key == EMPTY) {
                s->owner[i] = -1, s->depth[i] = 1e9f;
                s->normal[3 * i] = s->normal[3 * i + 1] = s->normal[3 * i + 2] = 0;
                continue;
            }
            const int64_t number = (int64_t)(key & INDEX_MASK);
            const double *a = s->tri + 9 * number, *b = a + 3, *c = a + 6, *flat = s->flat + 3 * number;
            double ray[3], p[3], n[3] = {flat[0], flat[1], flat[2]};
            ray_at(s, x, y, ray);
            const double depth = -s->away * s->away / depth_of(key);
            for (int j = 0; j < 3; j++) p[j] = s->eye[j] + ray[j] * depth;
            /* on the plane of the triangle exactly, whatever the steps of the depth */
            const double off = (a[0] - p[0]) * n[0] + (a[1] - p[1]) * n[1] + (a[2] - p[2]) * n[2];
            for (int j = 0; j < 3; j++) p[j] += n[j] * off;
            const double sign = ddot(flat, ray) > 0 ? -1.0 : 1.0;
            const int64_t row = s->row[number];
            if (row >= 0) {
                double e1[3], e2[3], d[3];
                for (int j = 0; j < 3; j++) e1[j] = b[j] - a[j], e2[j] = c[j] - a[j], d[j] = p[j] - a[j];
                const double d11 = ddot(e1, e1), d12 = ddot(e1, e2), d22 = ddot(e2, e2), g1 = ddot(d, e1), g2 = ddot(d, e2);
                const double det = dmax(d11 * d22 - d12 * d12, 1e-12);
                const double u = dmin(dmax((d22 * g1 - d12 * g2) / det, 0), 1), v = dmin(dmax((d11 * g2 - d12 * g1) / det, 0), 1);
                const float *k = s->bent + 9 * row;
                for (int j = 0; j < 3; j++) n[j] = k[j] * (1 - u - v) + k[3 + j] * u + k[6 + j] * v;
                const double l = dmax(sqrt(ddot(n, n)), 1e-9);
                for (int j = 0; j < 3; j++) n[j] /= l;
            }
            for (int j = 0; j < 3; j++) s->spot[3 * i + j] = (float)p[j], s->normal[3 * i + j] = (float)(n[j] * sign);
            s->depth[i] = (float)depth;
            s->owner[i] = s->whose[number];
        }
}

/* studio._round_edges: no real edge is a knife. From `normal` into `turned`. */
API void rrs_shot_edges(const Shot *s, int32_t r, int32_t top, int32_t end) {
    const int64_t last = (int64_t)s->w * s->h - 1;
    const int64_t steps[4] = {r, -r, (int64_t)r * s->w, -(int64_t)r * s->w};
    const float slack = (float)(0.012 * s->size + 2.0);
    for (int64_t i = (int64_t)top * s->w; i < (int64_t)end * s->w; i++) {
        float n[3] = {s->normal[3 * i], s->normal[3 * i + 1], s->normal[3 * i + 2]};
        if (s->owner[i] >= 0) {
            for (int k = 0; k < 4; k++) {
                const int64_t j = clipi(i + steps[k], 0, last);
                if (s->owner[j] != s->owner[i] || !(fabsf(s->depth[j] - s->depth[i]) < slack)) continue;
                for (int a = 0; a < 3; a++) n[a] += s->normal[3 * j + a] * 0.55f;
            }
            unit3(n);
        }
        for (int a = 0; a < 3; a++) s->turned[3 * i + a] = n[a];
    }
}

/* What a lamp sees: the depth of the nearest triangle at each pixel of a square picture. */
API void rrs_shadow(float *map, int32_t side, const float *tri, int64_t n, const Light *l, double g) {
    const float half = side / 2.0f, scale = (float)g;
    Tri t;
    for (int64_t i = 0; i < (int64_t)side * side; i++) map[i] = 1e30f;
    for (int64_t i = 0; i < n; i++) {
        const float *q = tri + 9 * i;
        double p[9];
        for (int c = 0; c < 9; c += 3) {
            p[c] = dot3(q + c, l->u) * scale + half;
            p[c + 1] = dot3(q + c, l->v) * scale + half;
            p[c + 2] = -dot3(q + c, l->way);
        }
        if (!has_pixels(p, side, 0, side) || !tri_ready(&t, p, 0.0, side, 0, side)) continue;
        for (int32_t y = t.top; y < t.end; y++) {
            int32_t left, right;
            double z;
            if (!tri_row(&t, y, side, &left, &right, &z)) continue;
            float *at = map + (size_t)y * side + left;
            const float z0 = (float)(z - FAR_MM), grow = (float)t.zx;
            const int32_t m = right - left;
            for (int32_t k = 0; k < m; k++) {
                const float d = z0 + (float)k * grow;
                at[k] = d < at[k] ? d : at[k];
            }
        }
    }
}

#define SOME 1024
typedef struct {
    float p[3][SOME], n[3][SOME], got[SOME], open[SOME], total[SOME];
    int64_t at[SOME];
    int32_t count;
} Points;

/* How much light of some lamps gets to these points, unless something stands in the way. */
static void lit(Points *q, const Light *lights, const float *maps, int32_t n_lights, int32_t side, double scale) {
    float cos_[SOME], fx[SOME], fy[SOME], z[SOME];
    const float g = (float)scale, half = side / 2.0f, slack = (float)(1.6 / scale), wide = (float)side;
    const int32_t n = q->count;
    for (int32_t i = 0; i < n; i++) q->got[i] = q->open[i] = q->total[i] = 0;
    for (int32_t k = 0; k < n_lights; k++) {
        const Light *l = lights + k;
        const float *map = maps + (size_t)k * side * side;
        for (int32_t i = 0; i < n; i++) {
            cos_[i] = q->n[0][i] * l->way[0] + q->n[1][i] * l->way[1] + q->n[2][i] * l->way[2];
            fx[i] = (q->p[0][i] * l->u[0] + q->p[1][i] * l->u[1] + q->p[2][i] * l->u[2]) * g + half;
            fy[i] = (q->p[0][i] * l->v[0] + q->p[1][i] * l->v[1] + q->p[2][i] * l->v[2]) * g + half;
            z[i] = -(q->p[0][i] * l->way[0] + q->p[1][i] * l->way[1] + q->p[2][i] * l->way[2]);
        }
        for (int32_t i = 0; i < n; i++) {
            float c = cos_[i];
            if (!(c > 0)) continue;
            c = c > 1 ? 1 : c;
            int is_free = 1;
            if (fx[i] > -1 && fx[i] < wide && fy[i] > -1 && fy[i] < wide)
                is_free = z[i] <= map[(size_t)(int32_t)fy[i] * side + (int32_t)fx[i]] + 0.6f + slack / fmaxf_(c, 0.25f);
            const float f = is_free ? c : 0;
            q->got[i] += l->glow * f, q->open[i] += f, q->total[i] += c;
        }
    }
}

/* The light of some lamps on the parts, added to `light` (what arrives, how open it is) and `other` (the most it could
 * be). In a small picture it is measured at every second pixel in both ways. */
API void rrs_shot_light(const Shot *s, const Light *lights, const float *maps, int32_t n_lights, int32_t side, double g, int32_t top, int32_t end) {
    Points q;
    const double lift = 0.0012 * s->size + 0.15;
    q.count = 0;
    for (int32_t y = top; y < end; y++)
        for (int32_t x = 0; x < s->w; x++) {
            const int64_t i = (int64_t)y * s->w + x;
            if (s->owner[i] >= 0 && !(s->plain && ((x | y) & 1))) {
                const double *flat = s->flat + 3 * (int64_t)(s->buffer[i] & INDEX_MASK);
                double ray[3];
                ray_at(s, x, y, ray);
                const double off = ddot(flat, ray) > 0 ? -lift : lift;
                for (int j = 0; j < 3; j++) {
                    q.p[j][q.count] = (float)(s->spot[3 * i + j] + flat[j] * off - s->whole[j]);
                    q.n[j][q.count] = s->normal[3 * i + j];
                }
                q.at[q.count++] = i;
            }
            if (q.count == SOME || (y == end - 1 && x == s->w - 1 && q.count)) {
                lit(&q, lights, maps, n_lights, side, g);
                for (int32_t k = 0; k < q.count; k++) {
                    const int64_t j = q.at[k];
                    s->light[2 * j] += q.got[k], s->light[2 * j + 1] += q.open[k], s->other[2 * j] += q.total[k];
                }
                q.count = 0;
            }
        }
}

/* … and on the floor round them, for the rows top … end of the picture of half the size. */
API void rrs_shot_ground(const Shot *s, const Light *lights, const float *maps, int32_t n_lights, int32_t side, double g, int32_t top, int32_t end) {
    Points q;
    const int32_t w = s->w / 2;
    q.count = 0;
    for (int32_t y = top; y < end; y++)
        for (int32_t x = 0; x < w; x++) {
            const int64_t i = (int64_t)y * w + x;
            if (s->ground_kind[i] == 2) {
                double ray[3];
                ray_at(s, 2 * x, 2 * y, ray);
                const double t = (s->floor - s->eye[2]) / ray[2];
                for (int j = 0; j < 3; j++) {
                    q.p[j][q.count] = (float)(s->eye[j] + ray[j] * t + (j == 2 ? 0.001 * s->size : 0.0) - s->whole[j]);
                    q.n[j][q.count] = j == 2 ? 1.0f : 0.0f;
                }
                q.at[q.count++] = i;
            }
            if (q.count == SOME || (y == end - 1 && x == w - 1 && q.count)) {
                lit(&q, lights, maps, n_lights, side, g);
                for (int32_t k = 0; k < q.count; k++) s->ground[q.at[k]] += q.got[k];
                q.count = 0;
            }
        }
}

/* Where the floor is (see ground_kind). How many pixels of it are near the parts. */
API int64_t rrs_shot_floor(const Shot *s, int32_t top, int32_t end) {
    const int32_t w = s->w / 2;
    int64_t near_ = 0;
    for (int32_t y = top; y < end; y++)
        for (int32_t x = 0; x < w; x++) {
            const int64_t i = (int64_t)y * w + x;
            double ray[3];
            ray_at(s, 2 * x, 2 * y, ray);
            s->ground[i] = 0;
            s->ground_kind[i] = 0;
            if (s->buffer[(size_t)2 * y * s->w + 2 * x] != EMPTY || !(ray[2] < -1e-4)) continue;
            const double t = (s->floor - s->eye[2]) / ray[2];
            const double dx = s->eye[0] + ray[0] * t - s->mid[0], dy = s->eye[1] + ray[1] * t - s->mid[1];
            const int is_near = sqrt(dx * dx + dy * dy) < 1.6 * s->size;
            s->ground_kind[i] = (uint8_t)(1 + is_near);
            near_ += is_near;
        }
    return near_;
}

/* The light on the floor → how dark it is there; `full`: the light where nothing is in the way. */
API void rrs_shot_shade(const Shot *s, double full, int32_t top, int32_t end) {
    const int32_t w = s->w / 2;
    for (int32_t y = top; y < end; y++)
        for (int32_t x = 0; x < w; x++) {
            const int64_t i = (int64_t)y * w + x;
            if (s->ground_kind[i] != 2) {
                s->ground[i] = 1;
                continue;
            }
            double ray[3];
            ray_at(s, 2 * x, 2 * y, ray);
            const double t = (s->floor - s->eye[2]) / ray[2];
            const double dx = s->eye[0] + ray[0] * t - s->mid[0], dy = s->eye[1] + ray[1] * t - s->mid[1];
            const double edge = dmin(dmax(1 - sqrt(dx * dx + dy * dy) / (1.6 * s->size), 0), 1) * 3;
            s->ground[i] = (float)(1 - (1 - dmin(dmax(s->ground[i] / full, 0), 1)) * dmin(edge, 1));
        }
}

/* The grain of the few lamps on the floor is smoothed away, without the parts bleeding in. One round, from `in` to `out`;
 * known: 1 where there is floor. The picture has no border: what leaves it on one side comes in on the other. */
API void rrs_floor_smooth(const float *in, const float *known, float *out, int32_t w, int32_t h, int32_t top, int32_t end) {
    for (int32_t y = top; y < end; y++) {
        const size_t here = (size_t)y * w;
        for (int32_t x = 0; x < w; x++) {
            const size_t i = here + x;
            if (!(known[i] > 0)) {
                out[i] = in[i];
                continue;
            }
            float total = 0, weight = 0;
            for (int32_t k = -2; k <= 2; k++) {
                const int32_t a = x + k < 0 ? x + k + w : x + k >= w ? x + k - w : x + k;
                const int32_t b = y + k < 0 ? y + k + h : y + k >= h ? y + k - h : y + k;
                const size_t p = here + a, q = (size_t)b * w + x;
                total += in[p] * known[p] + in[q] * known[q], weight += known[p] + known[q];
            }
            out[i] = total / weight;
        }
    }
}

/* Under the edge of a part the floor takes the shade of its neighbours. One round. */
API void rrs_floor_grow(const float *in, const float *known, float *out, float *known_out, int32_t w, int32_t h, int32_t top, int32_t end) {
    for (int32_t y = top; y < end; y++)
        for (int32_t x = 0; x < w; x++) {
            const size_t i = (size_t)y * w + x;
            out[i] = in[i], known_out[i] = known[i];
            if (known[i] > 0) continue;
            const size_t beside[4] = {(size_t)y * w + (x ? x - 1 : w - 1), (size_t)y * w + (x < w - 1 ? x + 1 : 0),
                                      (size_t)(y ? y - 1 : h - 1) * w + x, (size_t)(y < h - 1 ? y + 1 : 0) * w + x};
            float total = 0, weight = 0;
            for (int k = 0; k < 4; k++)
                if (known[beside[k]] > 0) total += in[beside[k]], weight += 1;
            if (weight > 0) out[i] = total / weight, known_out[i] = 1;
        }
}

/* What the lamps have given, as a share: ready for rrs_shot_calm. */
API void rrs_shot_sum(const Shot *s, int32_t lamps, int32_t top, int32_t end) {
    for (int64_t i = (int64_t)top * s->w; i < (int64_t)end * s->w; i++) {
        s->light[2 * i] *= (float)(2.0 / lamps); /* the half room is 2 pi, a white surface gives back 1/pi of what it gets */
        s->light[2 * i + 1] /= fmaxf_(s->other[2 * i], 1e-6f);
        if (s->known) {
            const int64_t x = i % s->w, y = i / s->w;
            s->known[i] = s->owner[i] >= 0 && !((x | y) & 1) ? 1.0f : 0.0f;
        }
    }
}

/* studio._calm, one round: the steps of the shadows of the few lamps are smoothed into one another, on one surface only.
 * From `light` (and `known`, if there is one) to `other` (`known_too`). */
API void rrs_shot_calm(const Shot *s, int32_t r, double slack_, int32_t top, int32_t end) {
    const int64_t last = (int64_t)s->w * s->h - 1;
    const int64_t steps[4] = {r, -r, (int64_t)r * s->w, -(int64_t)r * s->w};
    const float slack = (float)(slack_ * (r + 1));
    for (int64_t i = (int64_t)top * s->w; i < (int64_t)end * s->w; i++) {
        const float was = s->known ? s->known[i] : 1.0f;
        if (s->owner[i] < 0) continue;
        float a = s->light[2 * i] * was, b = s->light[2 * i + 1] * was, weight = was;
        const float *n = s->normal + 3 * i;
        for (int k = 0; k < 4; k++) {
            const int64_t j = clipi(i + steps[k], 0, last);
            if (s->owner[j] != s->owner[i] || !(fabsf(s->depth[j] - s->depth[i]) < slack)) continue;
            if (!(dot3(s->normal + 3 * j, n) > 0.94f)) continue;
            const float m = s->known ? s->known[j] : 1.0f;
            a += s->light[2 * j] * m, b += s->light[2 * j + 1] * m, weight += m;
        }
        if (weight > 0) a /= weight, b /= weight;
        else a = s->light[2 * i], b = s->light[2 * i + 1];
        s->other[2 * i] = a, s->other[2 * i + 1] = b;
        if (s->known) s->known_too[i] = weight > 0 ? 1.0f : 0.0f;
    }
}

/* A sliver with nobody beside it: like the last pixel that was measured. */
API void rrs_shot_slivers(const Shot *s) {
    const int64_t n = (int64_t)s->w * s->h;
    int64_t last = -1;
    for (int64_t i = 0; i < n; i++) {
        if (s->owner[i] < 0) continue;
        if (last < 0 || s->known[i] > 0) last = i;
        else s->light[2 * i] = s->light[2 * last], s->light[2 * i + 1] = s->light[2 * last + 1];
    }
}

/* ---- paint, zinc, chequered plate */
INLINE float hash(int64_t i, int64_t j, int64_t k, int64_t seed) {
    int64_t h = (int64_t)((uint64_t)i * 73856093u) ^ (int64_t)((uint64_t)j * 19349663u) ^ (int64_t)((uint64_t)k * 83492791u) ^ seed;
    h = (int64_t)((uint64_t)(h ^ (h >> 13)) * 1274126177u);
    return (float)((h ^ (h >> 16)) & 0xFFFF) / 65535;
}

/* Smooth random numbers -1 … 1 in space, blobs of `size` mm; `seeds` of them at the same places. The corners of the
 * last cell are kept: the next pixel is mostly in it too. */
typedef struct {
    int64_t cell[3];
    float size, corner[3][8];
    int32_t seeds, seed[3], filled;
} Noise;

static void noise_start(Noise *q, float size, int32_t seeds, int32_t a, int32_t b, int32_t c) {
    q->size = size, q->seeds = seeds, q->filled = 0;
    q->seed[0] = a, q->seed[1] = b, q->seed[2] = c;
}

INLINE void noise(Noise *q, const float *p, float *out) {
    int64_t i[3];
    float f[3];
    for (int k = 0; k < 3; k++) {
        const float v = p[k] / q->size;
        i[k] = floor_f(v);
        f[k] = v - (float)i[k];
        f[k] = f[k] * f[k] * (3 - 2 * f[k]);
    }
    if (!q->filled || i[0] != q->cell[0] || i[1] != q->cell[1] || i[2] != q->cell[2]) {
        for (int s = 0; s < q->seeds; s++)
            for (int k = 0; k < 8; k++) q->corner[s][k] = hash(i[0] + (k >> 2), i[1] + (k >> 1 & 1), i[2] + (k & 1), q->seed[s]);
        for (int k = 0; k < 3; k++) q->cell[k] = i[k];
        q->filled = 1;
    }
    for (int s = 0; s < q->seeds; s++) {
        const float *c = q->corner[s];
        const float a = c[0] + (c[1] - c[0]) * f[2], b = c[2] + (c[3] - c[2]) * f[2], d = c[4] + (c[5] - c[4]) * f[2], e = c[6] + (c[7] - c[6]) * f[2];
        const float g = a + (b - a) * f[1], h = d + (e - d) * f[1];
        out[s] = (g + (h - g) * f[0]) * 2 - 1;
    }
}

/* The flowers of zinc: which crystal each point is in, as a number 0 … 1. */
typedef struct {
    Noise bend;
    int64_t cell[3];
    float at[8][3], own[8], size;
    int32_t filled;
} Crystals;

INLINE float crystal(Crystals *q, const float *p) {
    float bend[3], v[3];
    int64_t i[3];
    noise(&q->bend, p, bend);
    for (int k = 0; k < 3; k++) {
        v[k] = p[k] / q->size + 0.35f * bend[k];
        i[k] = floor_f(v[k] - 0.5f);
    }
    if (!q->filled || i[0] != q->cell[0] || i[1] != q->cell[1] || i[2] != q->cell[2]) {
        for (int k = 0; k < 8; k++) {
            const int64_t x = i[0] + (k >> 2), y = i[1] + (k >> 1 & 1), z = i[2] + (k & 1);
            q->at[k][0] = (float)(x + 0.2 + 0.6 * hash(x, y, z, 11));
            q->at[k][1] = (float)(y + 0.2 + 0.6 * hash(x, y, z, 12));
            q->at[k][2] = (float)(z + 0.2 + 0.6 * hash(x, y, z, 13));
            q->own[k] = hash(x, y, z, 14);
        }
        for (int k = 0; k < 3; k++) q->cell[k] = i[k];
        q->filled = 1;
    }
    float best = 9, own = 0;
    for (int k = 0; k < 8; k++) {
        const float a = v[0] - q->at[k][0], b = v[1] - q->at[k][1], c = v[2] - q->at[k][2], d = a * a + b * b + c * c;
        if (d < best) best = d, own = q->own[k];
    }
    return own;
}

/* The raised lozenges of a chequered plate, by turns this way and that, on its two broad sides. */
static void chequers(const float *p, float *n) {
    int k = 0;
    if (fabsf(n[1]) > fabsf(n[k])) k = 1;
    if (fabsf(n[2]) > fabsf(n[k])) k = 2;
    const int ia = (k + 1) % 3, ib = (k + 2) % 3;
    const float step = 26.0f, c = 0.70710678f;
    const float i = (float)floor_f(p[ia] / step), j = (float)floor_f(p[ib] / step);
    const float u = p[ia] - (i + 0.5f) * step, v = p[ib] - (j + 0.5f) * step;
    const float way = ((int64_t)i + (int64_t)j) & 1 ? -1.0f : 1.0f;
    const float along = (u + way * v) * c, across = (v - way * u) * c;
    const float r2 = (along / 13.0f) * (along / 13.0f) + (across / 3.6f) * (across / 3.6f);
    const float edge = clipf(1.0f - fabsf(r2 - 0.8f) / 0.45f, 0, 1) * 0.55f; /* the flank of a lozenge */
    const float da = edge * across / 3.6f, db = edge * along / 13.0f;
    n[ia] += db * c - way * da * c;
    n[ib] += way * db * c + da * c;
    unit3(n);
}

/* A soft box in the sky of the studio (studio._box). */
typedef struct {
    float c[3], x[3], y[3], w, h, power;
} Box;

static Box box_at(float a, float b, float c, float w, float h, float power) {
    Box q;
    q.c[0] = a, q.c[1] = b, q.c[2] = c;
    unit3(q.c);
    q.x[0] = q.c[1], q.x[1] = -q.c[0], q.x[2] = 0;
    unit3(q.x);
    q.y[0] = q.x[1] * q.c[2] - q.x[2] * q.c[1];
    q.y[1] = q.x[2] * q.c[0] - q.x[0] * q.c[2];
    q.y[2] = q.x[0] * q.c[1] - q.x[1] * q.c[0];
    q.w = w, q.h = h, q.power = power;
    return q;
}

INLINE float in_box(const Box *b, const float *d, float soft) {
    const float f = dot3(d, b->c);
    if (!(f > 0.02f)) return 0;
    const float u = fabsf(dot3(d, b->x)) / f, v = fabsf(dot3(d, b->y)) / f;
    const float s = clipf((b->w + soft - u) / (2 * soft), 0, 1) * clipf((b->h + soft - v) / (2 * soft), 0, 1);
    return s * s * (3 - 2 * s) * b->power;
}

/* studio._studio: the light that comes from the direction d, blurred for a rough surface. */
INLINE float studio_light(const Box *boxes, const float *turn, const float *d, float rough) {
    const float q[3] = {dot3(turn, d), dot3(turn + 3, d), dot3(turn + 6, d)}, up = q[2], soft = 0.05f + 0.9f * rough;
    const float sky = 0.34f + 0.30f * clipf(up, -0.2f, 1) + 0.10f * clipf(q[0], -1, 1), floor_ = 0.23f + 0.06f * clipf(-up, 0, 1);
    const float k = clipf((up + 0.04f + 0.35f * rough) / (0.08f + 0.7f * rough), 0, 1);
    return floor_ * (1 - k) + sky * k + in_box(boxes, q, soft) + in_box(boxes + 1, q, soft) + in_box(boxes + 2, q, soft);
}

/* The finished picture: the rows top … end of `rgb`, half the size in both ways. `ground`: the shade of the floor at every
 * second pixel, or nothing. */
API void rrs_shot_develop(const Shot *s, const float *ground, uint8_t *rgb, int32_t top, int32_t end) {
    const int32_t w = s->w / 2, h = s->h / 2;
    const Box boxes[3] = {box_at(0.45f, -0.95f, 1.15f, 0.52f, 0.36f, 3.7f),  /* the main light: over the camera's left shoulder */
                          box_at(0.65f, 1.15f, 0.55f, 0.22f, 0.75f, 2.3f),   /* a tall strip on the right */
                          box_at(-1.0f, 0.25f, 0.75f, 0.9f, 0.16f, 1.7f)};   /* from behind: a bright rim */
    Noise coarse, fine, grain;
    Crystals flowers;
    noise_start(&coarse, 7.0f, 3, 1, 2, 3);
    noise_start(&fine, 2.6f, 3, 4, 5, 6);
    noise_start(&grain, 1.3f, 1, 21, 0, 0);
    noise_start(&flowers.bend, 3.0f, 3, 5, 6, 7);
    flowers.size = 5.0f, flowers.filled = 0;
    for (int32_t y = top; y < end; y++)
        for (int32_t x = 0; x < w; x++) {
            float sum[3] = {0, 0, 0};
            for (int part = 0; part < 4; part++) {
                const int32_t px = 2 * x + (part & 1), py = 2 * y + (part >> 1);
                const int64_t i = (int64_t)py * s->w + px;
                float light[3];
                if (s->owner[i] < 0) { /* the floor and the wall behind it, one sweep of grey */
                    const float fall = (float)py / s->h;
                    float grey = 1.18f - 0.42f * powf(fabsf(fall - 0.52f), 1.4f);
                    if (ground) grey *= ground[(size_t)y * w + x];
                    light[0] = 0.50f * grey, light[1] = 0.51f * grey, light[2] = 0.53f * grey;
                } else {
                    const float *look = s->looks + 7 * s->owner[i], *spot = s->spot + 3 * i;
                    float base[3] = {look[0], look[1], look[2]}, rough = look[3];
                    const float metal = look[4], uneven = look[5], got = s->light[2 * i], seen = s->light[2 * i + 1];
                    float n[3] = {s->normal[3 * i], s->normal[3 * i + 1], s->normal[3 * i + 2]}, toward[3], mirror[3];
                    double ray[3];
                    ray_at(s, px, py, ray);
                    const double l = sqrt(ddot(ray, ray));
                    for (int k = 0; k < 3; k++) toward[k] = (float)(-ray[k] / l);
                    if (s->plates[s->owner[i]]) chequers(spot, n);
                    if (uneven > 0 && !s->plain) { /* orange peel of the paint, the grain of a casting */
                        float a[3], b[3];
                        noise(&coarse, spot, a), noise(&fine, spot, b);
                        for (int k = 0; k < 3; k++) n[k] += (a[k] + 0.6f * b[k]) * uneven;
                        unit3(n);
                    }
                    if (look[6] > 0 && !s->plain) {
                        float g;
                        const float c = crystal(&flowers, spot);
                        noise(&grain, spot, &g);
                        for (int k = 0; k < 3; k++) base[k] *= 0.965f + 0.05f * c + 0.025f * g;
                        rough = clipf(rough + 0.08f * (c - 0.5f) + 0.03f * g, 0.12f, 0.8f);
                    }
                    const float cos_ = clipf(dot3(n, toward), 0.02f, 1), away = 1 - cos_, away5 = away * away * away * away * away;
                    for (int k = 0; k < 3; k++) mirror[k] = 2 * cos_ * n[k] - toward[k];
                    float fresnel[3], mean = 0;
                    for (int k = 0; k < 3; k++) {
                        const float f0 = 0.045f * (1 - metal) + base[k] * metal;
                        fresnel[k] = f0 + fmaxf_(fmaxf_(1 - rough, 0.1f) - f0, 0) * away5;
                        mean += fresnel[k] / 3;
                    }
                    const float gloss = studio_light(boxes, s->turn, mirror, rough);
                    const float open = clipf(seen * 1.15f, 0, 1); /* a gap mirrors the dark, not the lamp */
                    const float hidden = open >= 1 ? 1 : powf(open, 0.6f + 1.2f * (1 - rough));
                    const float bounce = 0.13f * clipf(0.55f - 0.45f * n[2], 0, 1) * (0.35f + 0.65f * seen); /* thrown back by the floor */
                    for (int k = 0; k < 3; k++)
                        light[k] = base[k] * (1 - metal) * (got * (1 - mean) + bounce + 0.03f) + fresnel[k] * (gloss * hidden + 0.02f);
                }
                for (int k = 0; k < 3; k++) { /* studio._develop: exposure, a film curve */
                    const float v = light[k] * 1.12f;
                    sum[k] += clipf(v * (2.51f * v + 0.03f) / (v * (2.43f * v + 0.59f) + 0.14f), 0, 1);
                }
            }
            const float dx = (float)x / w - 0.5f, dy = (float)y / h - 0.5f; /* a little darker in the corners */
            const float corner = 1 - 0.20f * powf((dx * dx + dy * dy) * 2, 1.3f);
            for (int k = 0; k < 3; k++)
                rgb[3 * ((size_t)y * w + x) + k] = (uint8_t)(powf(clipf(sum[k] / 4 * corner, 0, 1), 1 / 2.2f) * 255 + 0.5f);
        }
}

/* ---- shapes (core/surface.py) ----------------------------------------------------------------------------------- */
#define GRID 50.0 /* corners closer than 1/50 mm are one */

INLINE uint64_t scatter(uint64_t k) {
    k ^= k >> 33, k *= 0xff51afd7ed558ccdULL, k ^= k >> 33, k *= 0xc4ceb9fe1a85ec53ULL;
    return k ^ k >> 33;
}

/* The number of each key among the different ones, in the order they come; how many there are (-1: no memory). */
static int64_t number_keys(const int64_t *key, int64_t n, int64_t *number) {
    int64_t size = 16, count = 0;
    while (size < 2 * n) size *= 2;
    int64_t *slot = malloc((size_t)size * sizeof *slot);
    if (!slot) return -1;
    memset(slot, 0xFF, (size_t)size * sizeof *slot);
    for (int64_t i = 0; i < n; i++) {
        int64_t at = (int64_t)(scatter((uint64_t)key[i]) & (uint64_t)(size - 1));
        while (slot[at] >= 0 && key[slot[at]] != key[i]) at = (at + 1) & (size - 1);
        if (slot[at] < 0) slot[at] = i, number[i] = count++;
        else number[i] = number[slot[at]];
    }
    free(slot);
    return count;
}

/* The number of the point each corner of n triangles is at; how many points there are. */
static int64_t vertices(const double *tri, int64_t n, int64_t *number) {
    double lo[3] = {tri[0], tri[1], tri[2]}, hi[3] = {tri[0], tri[1], tri[2]};
    for (int64_t i = 0; i < 9 * n; i++) lo[i % 3] = dmin(lo[i % 3], tri[i]), hi[i % 3] = dmax(hi[i % 3], tri[i]);
    const uint64_t b = (uint64_t)rint((hi[1] - lo[1]) * GRID) + 1, c = (uint64_t)rint((hi[2] - lo[2]) * GRID) + 1;
    int64_t *key = malloc((size_t)(3 * n) * sizeof *key);
    if (!key) return -1;
    for (int64_t i = 0; i < 3 * n; i++) {
        const double *p = tri + 3 * i;
        key[i] = (int64_t)(((uint64_t)rint((p[0] - lo[0]) * GRID) * b + (uint64_t)rint((p[1] - lo[1]) * GRID)) * c + (uint64_t)rint((p[2] - lo[2]) * GRID));
    }
    const int64_t count = number_keys(key, 3 * n, number);
    free(key);
    return count;
}

/* How much a face counts at its corner k: by its area and its angle there. */
static double corner_weight(const double *t, int k) {
    const double *a = t + 3 * k, *b = t + 3 * ((k + 1) % 3), *c = t + 3 * ((k + 2) % 3);
    double u[3], v[3], w[3];
    for (int i = 0; i < 3; i++) u[i] = b[i] - a[i], v[i] = a[i] - c[i];
    w[0] = u[1] * v[2] - u[2] * v[1], w[1] = u[2] * v[0] - u[0] * v[2], w[2] = u[0] * v[1] - u[1] * v[0];
    const double cos_ = -ddot(u, v) / (dmax(sqrt(ddot(u, u)), 1e-12) * dmax(sqrt(ddot(v, v)), 1e-12));
    return sqrt(ddot(w, w)) * acos(dmin(dmax(cos_, -1), 1)) + 1e-12;
}

/* surface.corner_normals: the triangles that are part of a round surface into `which`, their three corner normals into
 * `bent` (room for all). How many; -1: no memory. */
API int64_t rrs_corner_normals(const double *tri, const double *normals, int64_t n, double cos_round, int64_t *which, float *bent) {
    int64_t *point = malloc((size_t)(3 * n) * sizeof *point), *order = malloc((size_t)(3 * n) * sizeof *order), *start = 0, found = -1;
    double *out = malloc((size_t)(9 * n) * sizeof *out), *weight = malloc((size_t)(3 * n) * sizeof *weight);
    if (point && order && out && weight) {
        const int64_t points = vertices(tri, n, point);
        if (points >= 0 && (start = calloc((size_t)points + 2, sizeof *start))) {
            found = 0;
            for (int64_t i = 0; i < 3 * n; i++) start[point[i] + 2]++;
            for (int64_t i = 0; i < points; i++) start[i + 2] += start[i + 1];
            for (int64_t i = 0; i < 3 * n; i++) order[start[point[i] + 1]++] = i;
            for (int64_t i = 0; i < 3 * n; i++) {
                weight[i] = -1;
                memcpy(out + 3 * i, normals + 3 * (i / 3), 3 * sizeof(double));
            }
            int any = 0;
            for (int64_t p = 0; p < points; p++) {
                const int64_t *at = order + start[p], many = start[p + 1] - start[p];
                const double *first = normals + 3 * (at[0] / 3);
                double most = 0; /* corners where all faces lie in one plane need no work: most of a sheet */
                for (int64_t i = 0; i < many; i++) most = dmax(most, 1.0 - ddot(normals + 3 * (at[i] / 3), first));
                if (!(most > 1e-4)) continue;
                any = 1;
                for (int64_t i = 0; i < many; i++) {
                    const double *mine = normals + 3 * (at[i] / 3);
                    double sum[3] = {0, 0, 0};
                    for (int64_t j = 0; j < many; j++) {
                        const double *other = normals + 3 * (at[j] / 3);
                        if (!(ddot(mine, other) > cos_round)) continue;
                        if (weight[at[j]] < 0) weight[at[j]] = corner_weight(tri + 9 * (at[j] / 3), (int)(at[j] % 3));
                        for (int k = 0; k < 3; k++) sum[k] += other[k] * weight[at[j]];
                    }
                    const double l = dmax(sqrt(ddot(sum, sum)), 1e-12);
                    for (int k = 0; k < 3; k++) out[3 * at[i] + k] = sum[k] / l;
                }
            }
            for (int64_t f = 0; any && f < n; f++) {
                const double *m = normals + 3 * f, *c = out + 9 * f;
                if (!(dmin(dmin(ddot(c, m), ddot(c + 3, m)), ddot(c + 6, m)) < 0.9998)) continue; /* a degree or more somewhere */
                for (int k = 0; k < 9; k++) bent[9 * found + k] = (float)c[k];
                which[found++] = f;
            }
        }
    }
    free(point), free(order), free(start), free(out), free(weight);
    return found;
}

/* surface.crease_edges: the edges sharper than `cos_sharp` and the open ones. Of each: its first face, the side of that,
 * the second face (or the first again) into `edges` (room for 3 n of them). How many; -1: no memory. */
API int64_t rrs_crease_edges(const double *tri, const double *normals, int64_t n, double cos_sharp, int64_t *edges) {
    int64_t *point = malloc((size_t)(3 * n) * sizeof *point), *key = calloc((size_t)(3 * n), sizeof *key), *number = malloc((size_t)(3 * n) * sizeof *number), found = -1;
    if (point && key && number) {
        const int64_t points = vertices(tri, n, point);
        if (points >= 0) {
            for (int64_t i = 0; i < 3 * n; i++) { /* all first sides, then all second ones … */
                const int64_t f = i % n, s = i / n, a = point[3 * f + s], b = point[3 * f + (s + 1) % 3];
                key[i] = a < b ? a * points + b : b * points + a;
            }
            const int64_t many = number_keys(key, 3 * n, number);
            if (many >= 0) {
                memset(edges, 0xFF, (size_t)(3 * many) * sizeof *edges);
                for (int64_t i = 0; i < 3 * n; i++) {
                    const int64_t f = i % n, s = i / n;
                    int64_t *e = edges + 3 * number[i];
                    if (point[3 * f + s] == point[3 * f + (s + 1) % 3]) continue; /* no length */
                    if (e[0] < 0) e[0] = f, e[1] = s;
                    else if (e[2] < 0) e[2] = f;
                }
                found = 0;
                for (int64_t i = 0; i < many; i++) {
                    const int64_t *e = edges + 3 * i;
                    if (e[0] < 0 || (e[2] >= 0 && !(ddot(normals + 3 * e[0], normals + 3 * e[2]) < cos_sharp))) continue;
                    const int64_t f = e[0], s = e[1], g = e[2] < 0 ? e[0] : e[2];
                    edges[3 * found] = f, edges[3 * found + 1] = s, edges[3 * found + 2] = g;
                    found++;
                }
            }
        }
    }
    free(point), free(key), free(number);
    return found;
}

/* Triangles turned and moved - the rows of `m` are what x, y, z of a point count in the new x, y, z, the last what is
 * added - and of them those that can have the middle of a pixel of a picture w by h in them, into `out`; their numbers into
 * `which`. How many. */
API int64_t rrs_turn(const double *tri, int64_t n, const double *m, int32_t w, int32_t h, double *out, int64_t *which) {
    int64_t found = 0;
    for (int64_t i = 0; i < n; i++) {
        double *p = out + 9 * found;
        for (int c = 0; c < 9; c += 3) {
            const double *q = tri + 9 * i + c;
            for (int k = 0; k < 3; k++) p[c + k] = q[0] * m[k] + q[1] * m[3 + k] + q[2] * m[6 + k] + m[9 + k];
        }
        if (has_pixels(p, w, 0, h)) which[found++] = i;
    }
    return found;
}

/* The triangles of a photograph as the camera sees them, for the depth buffer: -1/z runs evenly over the picture. */
API void rrs_shot_screen(const Shot *s, double *out, int64_t from, int64_t to) {
    for (int64_t i = 3 * from; i < 3 * to; i++) {
        const double *p = s->tri + 3 * i, q[3] = {p[0] - s->eye[0], p[1] - s->eye[1], p[2] - s->eye[2]}, z = ddot(q, s->ahead);
        out[3 * i] = s->w / 2.0 + s->focal * ddot(q, s->right) / z;
        out[3 * i + 1] = s->h / 2.0 - s->focal * ddot(q, s->up) / z;
        out[3 * i + 2] = -s->away * s->away / z;
    }
}

/* core/unfold.py: from points along their directions to the next of n triangles: how far, and which (-1: none). */
API void rrs_through(const double *tri, int64_t n, const double *at, const double *way, int64_t from, int64_t to, double *far_, int64_t *which) {
    for (int64_t i = from; i < to; i++) {
        const double *o = at + 3 * i, *d = way + 3 * i;
        double best = HUGE_VAL;
        int64_t hit = -1;
        for (int64_t k = 0; k < n; k++) {
            const double *p = tri + 9 * k;
            const double a[3] = {p[3] - p[0], p[4] - p[1], p[5] - p[2]}, b[3] = {p[6] - p[0], p[7] - p[1], p[8] - p[2]};
            const double h[3] = {d[1] * b[2] - d[2] * b[1], d[2] * b[0] - d[0] * b[2], d[0] * b[1] - d[1] * b[0]};
            const double det = ddot(a, h);
            if (!(fabs(det) > 1e-9)) continue;
            const double s[3] = {o[0] - p[0], o[1] - p[1], o[2] - p[2]}, u = ddot(s, h) / det;
            if (!(u > -1e-4 && u < 1.0001)) continue;
            const double q[3] = {s[1] * a[2] - s[2] * a[1], s[2] * a[0] - s[0] * a[2], s[0] * a[1] - s[1] * a[0]}, v = ddot(d, q) / det;
            if (!(v > -1e-4 && u + v < 1.0001)) continue;
            const double t = ddot(b, q) / det;
            if (t > 0.05 && t < best) best = t, hit = k;
        }
        far_[i] = best, which[i] = hit;
    }
}

/* For the check that Python and C mean the same by an Item, a Camera, a Shot, a Light, a Seen, a Run. */
API int64_t rrs_size(int32_t which) {
    const size_t sizes[6] = {sizeof(Item), sizeof(Camera), sizeof(Shot), sizeof(Light), sizeof(Seen), sizeof(Run)};
    return (int64_t)sizes[which];
}
