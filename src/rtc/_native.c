#define PY_SSIZE_T_CLEAN
#include <Python.h>
#define NPY_NO_DEPRECATED_API NPY_1_7_API_VERSION
#include <numpy/arrayobject.h>

#include <math.h>
#ifndef _WIN32
#include <stdatomic.h>
#endif
#include <stdint.h>
#include <stdlib.h>
#include <string.h>

#ifdef __APPLE__
#include <dispatch/dispatch.h>
#elif defined(_WIN32)
#ifndef WIN32_LEAN_AND_MEAN
#define WIN32_LEAN_AND_MEAN
#endif
#include <windows.h>
#else
#include <pthread.h>
#include <unistd.h>
#endif

#ifndef M_PI
#define M_PI 3.14159265358979323846
#endif

enum {
    MODE_PLANE = 0,
    MODE_CONIC = 1,
    MODE_ASPHERE = 2,
    MODE_BRACKET = 3,
    MODE_ANAMORPHIC = 6
};

enum {
    COL_CX = 0,
    COL_KX = 1,
    COL_CY = 2,
    COL_KY = 3,
    COL_EVEN = 4,
    COL_XP = 12,
    COL_YP = 28,
    COL_FOCAL = 44,
    COL_ORDER = 45,
    COL_NTERM = 46,
    COL_POWER_X = 47,
    COL_POWER_Y = 48,
    COL_HAS_EVEN = 49,
    COL_HAS_XY = 50,
    ROW_WIDTH = 51
};

enum {
    TANGENT_WIDTH = 7,
    INDEX_BEFORE = -130,
    INDEX_AFTER = -131
};

static inline double fmax_nan(double a, double b) {
    if (a != a || b != b) return NAN;
    return a >= b ? a : b;
}

static inline void sag_eval(const double *row, double x, double y,
                            double *out_z, double *out_zx, double *out_zy) {
    double cx = row[COL_CX];
    double cy = row[COL_CY];
    double a = (1.0 + row[COL_KX]) * cx * cx;
    double b = (1.0 + row[COL_KY]) * cy * cy;
    double x2 = x * x;
    double y2 = y * y;
    double rad = 1.0 - a * x2 - b * y2;
    double S = sqrt(fmax_nan(rad, 0.0));
    double Q = 1.0 + S;
    double z = (cx * x2 + cy * y2) / Q;
    double zx, zy;
    if (S > 0.0) {
        double inv_SQ = 1.0 / (S * Q);
        double inv_Q = 1.0 / Q;
        zx = x * (2.0 * cx * inv_Q + z * a * inv_SQ);
        zy = y * (2.0 * cy * inv_Q + z * b * inv_SQ);
    } else {
        zx = 0.0;
        zy = 0.0;
    }
    if (row[COL_HAS_EVEN] != 0.0) {
        double r2 = x2 + y2;
        double power = 1.0;
        double f = 0.0;
        double f1 = 0.0;
        for (int i = 1; i <= 8; i++) {
            double alpha = row[COL_EVEN + i - 1];
            if (alpha != 0.0) {
                f += alpha * power * r2;
                f1 += (double)i * alpha * power;
            }
            power *= r2;
        }
        z += f;
        zx += 2.0 * f1 * x;
        zy += 2.0 * f1 * y;
    }
    if (row[COL_HAS_XY] != 0.0) {
        double px = 1.0, py = 1.0;
        for (int i = 1; i <= 16; i++) {
            double ax = row[COL_XP + i - 1];
            double by = row[COL_YP + i - 1];
            if (ax != 0.0) {
                z += ax * px * x;
                zx += (double)i * ax * px;
            }
            if (by != 0.0) {
                z += by * py * y;
                zy += (double)i * by * py;
            }
            px *= x;
            py *= y;
        }
    }
    *out_z = z;
    *out_zx = zx;
    *out_zy = zy;
}

static inline void poly_eval(const double *row, double x, double y,
                             double *oz, double *ozx, double *ozy,
                             double *ozxx, double *ozxy, double *ozyy) {
    double z = 0.0, zx = 0.0, zy = 0.0, zxx = 0.0, zxy = 0.0, zyy = 0.0;
    if (row[COL_HAS_EVEN] != 0.0) {
        double r2 = x * x + y * y;
        double f = 0.0, f1 = 0.0, f2 = 0.0;
        double power = 1.0, lower = 0.0;
        for (int i = 1; i <= 8; i++) {
            double alpha = row[COL_EVEN + i - 1];
            if (alpha != 0.0) {
                f += alpha * power * r2;
                f1 += (double)i * alpha * power;
                f2 += (double)(i * (i - 1)) * alpha * lower;
            }
            lower = power;
            power *= r2;
        }
        z += f;
        zx += 2.0 * x * f1;
        zy += 2.0 * y * f1;
        zxx += 2.0 * f1 + 4.0 * x * x * f2;
        zxy += 4.0 * x * y * f2;
        zyy += 2.0 * f1 + 4.0 * y * y * f2;
    }
    if (row[COL_HAS_XY] != 0.0) {
        double px = 1.0, py = 1.0, qx = 0.0, qy = 0.0;
        for (int i = 1; i <= 16; i++) {
            double ax = row[COL_XP + i - 1];
            double by = row[COL_YP + i - 1];
            if (ax != 0.0) {
                z += ax * px * x;
                zx += (double)i * ax * px;
                zxx += (double)(i * (i - 1)) * ax * qx;
            }
            if (by != 0.0) {
                z += by * py * y;
                zy += (double)i * by * py;
                zyy += (double)(i * (i - 1)) * by * qy;
            }
            qx = px; qy = py;
            px *= x; py *= y;
        }
    }
    *oz = z; *ozx = zx; *ozy = zy;
    *ozxx = zxx; *ozxy = zxy; *ozyy = zyy;
}

static inline void hessian_eval(const double *row, double x, double y,
                                double z, double zx, double zy,
                                double *ozxx, double *ozxy, double *ozyy) {
    double cx = row[COL_CX], cy = row[COL_CY];
    double a = (1.0 + row[COL_KX]) * cx * cx;
    double b = (1.0 + row[COL_KY]) * cy * cy;
    double S = sqrt(fmax_nan(1.0 - a * x * x - b * y * y, 0.0));
    double Q = 1.0 + S;
    double pz, px1, py1, pxx, pxy, pyy;
    if (row[COL_HAS_EVEN] != 0.0 || row[COL_HAS_XY] != 0.0) {
        poly_eval(row, x, y, &pz, &px1, &py1, &pxx, &pxy, &pyy);
    } else {
        pz = px1 = py1 = pxx = pxy = pyy = 0.0;
    }
    double bz = z - pz, bzx = zx - px1, bzy = zy - py1;
    double Sx = 0.0, Sy = 0.0, Sxx = 0.0, Sxy = 0.0, Syy = 0.0;
    if (S > 0.0) {
        double inv_S = 1.0 / S;
        double inv_S3 = inv_S * inv_S * inv_S;
        Sx = -a * x * inv_S;
        Sy = -b * y * inv_S;
        Sxx = -a * inv_S - a * a * x * x * inv_S3;
        Sxy = -a * b * x * y * inv_S3;
        Syy = -b * inv_S - b * b * y * y * inv_S3;
    }
    double inv_Q = 1.0 / Q;
    *ozxx = (2.0 * cx - 2.0 * bzx * Sx - bz * Sxx) * inv_Q + pxx;
    *ozxy = (-bzy * Sx - bz * Sxy - bzx * Sy) * inv_Q + pxy;
    *ozyy = (2.0 * cy - 2.0 * bzy * Sy - bz * Syy) * inv_Q + pyy;
}

static inline void sag_deriv_eval(const double *row, int col, double x, double y,
                                  double z, double zx, double zy,
                                  double *odz, double *odzx, double *odzy) {
    if (col >= COL_XP) {
        int i = col < COL_YP ? (col - COL_XP + 1) : (col - COL_YP + 1);
        double u = col < COL_YP ? x : y;
        double lower = 1.0;
        for (int m = 0; m < i - 1; m++) lower *= u;
        *odz = lower * u;
        *odzx = col < COL_YP ? (double)i * lower : 0.0;
        *odzy = col >= COL_YP ? (double)i * lower : 0.0;
        return;
    }
    if (col >= COL_EVEN) {
        int i = col - COL_EVEN + 1;
        double r2 = x * x + y * y;
        double lower = 1.0;
        for (int m = 0; m < i - 1; m++) lower *= r2;
        *odz = lower * r2;
        *odzx = 2.0 * (double)i * lower * x;
        *odzy = 2.0 * (double)i * lower * y;
        return;
    }
    double cx = row[COL_CX], cy = row[COL_CY];
    double a = (1.0 + row[COL_KX]) * cx * cx;
    double b = (1.0 + row[COL_KY]) * cy * cy;
    double x2 = x * x, y2 = y * y;
    double S = sqrt(fmax_nan(1.0 - a * x2 - b * y2, 0.0));
    double Q = 1.0 + S;
    double pz = 0.0, px1 = 0.0, py1 = 0.0, pxx, pxy, pyy;
    if (row[COL_HAS_EVEN] != 0.0 || row[COL_HAS_XY] != 0.0) {
        poly_eval(row, x, y, &pz, &px1, &py1, &pxx, &pxy, &pyy);
    }
    double bz = z - pz, bzx = zx - px1, bzy = zy - py1;
    double dU = 0.0, da = 0.0, db = 0.0, dcx = 0.0, dcy = 0.0;
    if (col == COL_CX) {
        dU = x2; da = 2.0 * (1.0 + row[COL_KX]) * cx; dcx = 1.0;
    } else if (col == COL_CY) {
        dU = y2; db = 2.0 * (1.0 + row[COL_KY]) * cy; dcy = 1.0;
    } else if (col == COL_KX) {
        da = cx * cx;
    } else {
        db = cy * cy;
    }
    if (!(S > 0.0)) {
        *odz = dU / Q;
        *odzx = 0.0;
        *odzy = 0.0;
        return;
    }
    double inv_S = 1.0 / S;
    double inv_S2 = inv_S * inv_S;
    double inv_Q = 1.0 / Q;
    double dS = -(da * x2 + db * y2) * (0.5 * inv_S);
    double Sx = -a * x * inv_S, Sy = -b * y * inv_S;
    double dSx = -da * x * inv_S + a * x * dS * inv_S2;
    double dSy = -db * y * inv_S + b * y * dS * inv_S2;
    double dz = (dU - bz * dS) * inv_Q;
    *odz = dz;
    *odzx = (2.0 * dcx * x - dz * Sx - bz * dSx - bzx * dS) * inv_Q;
    *odzy = (2.0 * dcy * y - dz * Sy - bz * dSy - bzy * dS) * inv_Q;
}

static inline double bracket_newton(const double *row, double x0, double y0, double z0,
                                    double l, double m, double n) {
    if (n == 0.0) return NAN;
    double t = -z0 / n;
    double zs, zx, zy;
    sag_eval(row, x0 + t * l, y0 + t * m, &zs, &zx, &zy);
    double ft = zs - z0 - t * n;
    if (ft == 0.0) return t;
    double scale = fmax_nan(1.0, fabs(t));
    double step = 1e-3 * scale;
    double lo = NAN, hi = NAN;
    int lo_pos = 0, bracketed = 0;
    int pos = ft > 0.0;
    for (int it = 0; it < 80; it++) {
        double a = t - step;
        double b = t + step;
        double za, zb, tmp1, tmp2;
        sag_eval(row, x0 + a * l, y0 + a * m, &za, &tmp1, &tmp2);
        double fa = za - z0 - a * n;
        if (fa == 0.0) return a;
        if ((fa > 0.0) != pos) {
            lo = a; hi = t; lo_pos = !pos; bracketed = 1;
            break;
        }
        sag_eval(row, x0 + b * l, y0 + b * m, &zb, &tmp1, &tmp2);
        double fb = zb - z0 - b * n;
        if (fb == 0.0) return b;
        if ((fb > 0.0) != pos) {
            lo = t; hi = b; lo_pos = pos; bracketed = 1;
            break;
        }
        step *= 1.7;
        if (step > 1e6 * scale) break;
    }
    if (!bracketed) return NAN;
    double T = t;
    sag_eval(row, x0 + T * l, y0 + T * m, &zs, &zx, &zy);
    double f = zs - (z0 + T * n);
    double dF = zx * l + zy * m - n;
    for (int it = 0; it < 200; it++) {
        double mid = 0.5 * (lo + hi);
        double tn = (dF != 0.0) ? (T - f / dF) : mid;
        if (!(lo < tn && tn < hi)) tn = mid;
        sag_eval(row, x0 + tn * l, y0 + tn * m, &zs, &zx, &zy);
        double fn = zs - (z0 + tn * n);
        if ((fn > 0.0) == lo_pos) lo = tn; else hi = tn;
        double ta = T;
        T = tn;
        double tol = 1e-14 * fmax_nan(1.0, fabs(tn));
        if (fn == 0.0 || fabs(tn - ta) < tol || (hi - lo) < tol) break;
        f = fn;
        dF = zx * l + zy * m - n;
    }
    return T;
}

static inline int conic_intersect(double c, double k, double x0, double y0, double z0,
                                  double l, double m, double n, double *out_t) {
    double t1 = -z0 / n;
    double x = x0 + t1 * l;
    double y = y0 + t1 * m;
    double A = c * (l * l + m * m + (1.0 + k) * n * n);
    double B = c * (x * l + y * m) - n;
    double C = c * (x * x + y * y);
    double disc = B * B - A * C;
    if (disc < 0.0) {
        *out_t = NAN;
        return 1;
    }
    double den = B + copysign(sqrt(disc), B);
    double t2 = (den != 0.0) ? (-C / den) : NAN;
    double t = t1 + t2;
    int branch = (1.0 - (1.0 + k) * c * (t2 * n)) >= -1e-12;
    *out_t = t;
    return isfinite(t) && branch;
}

static inline int asphere_intersect(const double *row,
                                    double x0, double y0, double z0,
                                    double l, double m, double n,
                                    double *out_t, double *out_zs, double *out_zx, double *out_zy) {
    double t;
    if (conic_intersect(row[COL_CY], row[COL_KY], x0, y0, z0, l, m, n, &t) && isfinite(t)) {
        double T = t;
        double cx = row[COL_CX], cy = row[COL_CY];
        double a = (1.0 + row[COL_KX]) * cx * cx;
        double b = (1.0 + row[COL_KY]) * cy * cy;
        int rot_even = (cx == cy && a == b && row[COL_HAS_XY] == 0.0);
        if (rot_even) {
            int max_i = 0;
            for (int i = 8; i >= 1; i--) {
                if (row[COL_EVEN + i - 1] != 0.0) { max_i = i; break; }
            }
            for (int it = 0; it < 30; it++) {
                double x = x0 + T * l, y = y0 + T * m;
                double r2 = x * x + y * y;
                double rad = 1.0 - a * r2;
                double S = sqrt(rad > 0.0 ? rad : 0.0);
                double Q = 1.0 + S;
                double z = (cx * r2) / Q;
                double g = (S > 0.0) ? (cx / S) : 0.0;
                if (max_i > 0) {
                    double f = 0.0, f1 = 0.0;
                    for (int i = max_i; i >= 1; i--) {
                        double al = row[COL_EVEN + i - 1];
                        f = (f + al) * r2;
                        f1 = f1 * r2 + (double)i * al;
                    }
                    z += f;
                    g += 2.0 * f1;
                }
                double zx = g * x, zy = g * y;
                double dt = -(z - (z0 + T * n)) / (zx * l + zy * m - n);
                T += dt;
                if (isfinite(dt) && fabs(dt) < 1e-14 * fmax_nan(1.0, fabs(T))) {
                    double xf = x0 + T * l, yf = y0 + T * m;
                    double r2f = xf * xf + yf * yf;
                    double Sf = sqrt((1.0 - a * r2f) > 0.0 ? (1.0 - a * r2f) : 0.0);
                    double zf = (cx * r2f) / (1.0 + Sf);
                    double gf = (Sf > 0.0) ? (cx / Sf) : 0.0;
                    if (max_i > 0) {
                        double ff = 0.0, f1f = 0.0;
                        for (int i = max_i; i >= 1; i--) {
                            double al = row[COL_EVEN + i - 1];
                            ff = (ff + al) * r2f;
                            f1f = f1f * r2f + (double)i * al;
                        }
                        zf += ff;
                        gf += 2.0 * f1f;
                    }
                    *out_t = T;
                    *out_zs = zf;
                    *out_zx = gf * xf;
                    *out_zy = gf * yf;
                    return 1;
                }
            }
        } else {
            for (int it = 0; it < 30; it++) {
                double zs, zx, zy;
                sag_eval(row, x0 + T * l, y0 + T * m, &zs, &zx, &zy);
                double dt = -(zs - (z0 + T * n)) / (zx * l + zy * m - n);
                T += dt;
                if (isfinite(dt) && fabs(dt) < 1e-14 * fmax_nan(1.0, fabs(T))) {
                    sag_eval(row, x0 + T * l, y0 + T * m, out_zs, out_zx, out_zy);
                    *out_t = T;
                    return 1;
                }
            }
        }
    }
    double tb = bracket_newton(row, x0, y0, z0, l, m, n);
    *out_t = tb;
    if (isfinite(tb)) {
        sag_eval(row, x0 + tb * l, y0 + tb * m, out_zs, out_zx, out_zy);
        return 1;
    }
    return 0;
}

static inline double intersect_eval(int mode, const double *row,
                                    double x0, double y0, double z0,
                                    double l, double m, double n) {
    if (mode == MODE_PLANE || mode == MODE_ANAMORPHIC) {
        return n != 0.0 ? (-z0 / n) : NAN;
    }
    if (mode == MODE_CONIC) {
        double t;
        if (conic_intersect(row[COL_CY], row[COL_KY], x0, y0, z0, l, m, n, &t)) {
            return t;
        }
        return bracket_newton(row, x0, y0, z0, l, m, n);
    }
    if (mode == MODE_ASPHERE) {
        double t, zs, zx, zy;
        asphere_intersect(row, x0, y0, z0, l, m, n, &t, &zs, &zx, &zy);
        return t;
    }
    return bracket_newton(row, x0, y0, z0, l, m, n);
}

static inline int clipped_eval(const double *ap, double x, double y) {
    int code = (int)ap[0];
    if (code == 0) return 0;
    double dx = x - ap[3];
    double dy = y - ap[4];
    double a = ap[1];
    double b = ap[2];
    double r2 = dx * dx + dy * dy;
    if (code == 1 || code == 2 || code == 10) r2 *= ap[6];
    if (code == 1) return r2 > b * b || r2 < a * a;
    if (code == 2) return a * a <= r2 && r2 < b * b;
    if (code == 3) {
        int n_arm = (int)b;
        double half = fabs(a) * 0.5;
        for (int k = 0; k < n_arm; k++) {
            double th = -2.0 * M_PI * (double)k / (double)n_arm;
            double ct = cos(th), st = sin(th);
            if (ct * dx + st * dy >= 0.0 && fabs(-st * dx + ct * dy) <= half) return 1;
        }
        return 0;
    }
    if (code == 4 || code == 5) {
        int inside = fabs(dx) <= a && fabs(dy) <= b;
        return code == 4 ? !inside : inside;
    }
    if (code == 6 || code == 7) {
        double q = (a != 0.0 && b != 0.0) ? ((dx * dx) / (a * a) + (dy * dy) / (b * b)) : INFINITY;
        return code == 6 ? !(q < 1.0) : (q <= 1.0);
    }
    double r = ap[5];
    return 0.0 < r * r && r * r < r2;
}

static inline void rot3(const double *pose, double x, double y, double z,
                        double *ox, double *oy, double *oz) {
    *ox = pose[0] * x + pose[1] * y + pose[2] * z;
    *oy = pose[4] * x + pose[5] * y + pose[6] * z;
    *oz = pose[8] * x + pose[9] * y + pose[10] * z;
}

typedef struct {
    int S;
    int last;
    int has_poses;
    int has_dposes;
    const int64_t *mode;
    const double *P;
    const double *AP;
    const double *vz;
    const double *nafter;
    const uint8_t *mirror;
    const double *sign;
    const int64_t *index;
    const double *poses;
    const double *dposes;
    double n0;
    double lam;
} SysView;

typedef struct {
    int P_vars;
    int has_links;
    const double *dvz;
    const int64_t *ptr;
    const int64_t *lvar;
    const int64_t *lcol;
    const double *lmult;
    const int64_t *slot;
    int n_slots;
} TanView;

static inline void walk_plain_coaxial(
    const SysView *sys, int last, int arrive, int stop_on_tir,
    double X, double Y, double Z, double L, double M, double N,
    int out_mode, double *out_ray,
    double *out_x, double *out_y, int64_t *out_err, int64_t *out_vig
) {
    double n_cur = sys->n0;
    double opl = 0.0;
    int64_t error = 0;
    int64_t vig = 0;
    const int S = sys->S;

    for (int k = 0; k <= last; k++) {
        const double *row = sys->P + (size_t)k * ROW_WIDTH;
        int kind = (int)sys->mode[k];
        double zl = Z - sys->vz[k];
        double t;
        double zs_pre = 0.0, zx_pre = 0.0, zy_pre = 0.0;
        int have_sag = 0;
        if (kind == MODE_CONIC) {
            if (!conic_intersect(row[COL_CY], row[COL_KY], X, Y, zl, L, M, N, &t)) {
                t = bracket_newton(row, X, Y, zl, L, M, N);
            }
        } else if (kind == MODE_ASPHERE) {
            have_sag = asphere_intersect(row, X, Y, zl, L, M, N, &t, &zs_pre, &zx_pre, &zy_pre);
        } else if (kind == MODE_PLANE || kind == MODE_ANAMORPHIC) {
            t = (N != 0.0) ? (-zl / N) : NAN;
        } else {
            t = intersect_eval(kind, row, X, Y, zl, L, M, N);
        }
        if (!isfinite(t)) {
            error = sys->index[k];
            if (out_mode == 1) {
                for (int q = k; q < S; q++) {
                    double *dst = out_ray + (size_t)q * 7;
                    dst[0] = NAN; dst[1] = NAN; dst[2] = NAN;
                    dst[3] = NAN; dst[4] = NAN; dst[5] = NAN; dst[6] = NAN;
                }
            } else if (out_mode == 2) {
                out_ray[0] = NAN; out_ray[1] = NAN; out_ray[2] = NAN;
                out_ray[3] = NAN; out_ray[4] = NAN; out_ray[5] = NAN; out_ray[6] = NAN;
            } else if (out_mode == 3) {
                if (k == 0) {
                    for (int q = 0; q < 14; q++) out_ray[q] = NAN;
                } else {
                    for (int q = 7; q < 14; q++) out_ray[q] = NAN;
                }
            }
            *out_x = arrive ? NAN : X;
            *out_y = arrive ? NAN : Y;
            *out_err = error;
            *out_vig = vig;
            return;
        }
        if (k > 0) opl += fabs(n_cur) * t;
        X += t * L;
        Y += t * M;
        zl += t * N;
        Z = zl + sys->vz[k];
        const double *ap = sys->AP + (size_t)k * 7;
        if (vig == 0 && ap[0] != 0.0 && clipped_eval(ap, X, Y)) {
            vig = sys->index[k];
        }
        if (arrive && k == last) {
            *out_x = X; *out_y = Y; *out_err = error; *out_vig = vig;
            return;
        }
        double focal = row[COL_FOCAL];
        int is_lens = (kind == MODE_ANAMORPHIC) || (kind == MODE_PLANE && focal != 0.0);
        double n2 = sys->nafter[k];
        if (is_lens) {
            double px = (kind == MODE_ANAMORPHIC) ? row[COL_POWER_X] : (1.0 / focal);
            double py = (kind == MODE_ANAMORPHIC) ? row[COL_POWER_Y] : (1.0 / focal);
            double inv_N = 1.0 / N;
            double ux = (n_cur * L * inv_N - X * px) / n2;
            double uy = (n_cur * M * inv_N - Y * py) / n2;
            double inv_w = 1.0 / sqrt(ux * ux + uy * uy + 1.0);
            double s = n2 < 0.0 ? -1.0 : 1.0;
            L = s * ux * inv_w;
            M = s * uy * inv_w;
            N = s * inv_w;
        } else {
            double zs, zx, zy;
            if (have_sag) {
                zs = zs_pre; zx = zx_pre; zy = zy_pre;
            } else if (kind == MODE_PLANE && row[COL_HAS_EVEN] == 0.0 && row[COL_HAS_XY] == 0.0 && row[COL_CX] == 0.0 && row[COL_CY] == 0.0) {
                zx = 0.0; zy = 0.0;
            } else if (kind == MODE_CONIC && row[COL_HAS_EVEN] == 0.0 && row[COL_HAS_XY] == 0.0 && row[COL_CX] == row[COL_CY] && row[COL_KX] == row[COL_KY]) {
                double c = row[COL_CY];
                double a = (1.0 + row[COL_KY]) * c * c;
                double r2 = X * X + Y * Y;
                double Srad = sqrt(fmax_nan(1.0 - a * r2, 0.0));
                if (Srad > 0.0) {
                    double fac = c / Srad;
                    zx = X * fac;
                    zy = Y * fac;
                } else {
                    zx = 0.0; zy = 0.0;
                }
            } else {
                sag_eval(row, X, Y, &zs, &zx, &zy);
            }
            double inv_w = 1.0 / sqrt(zx * zx + zy * zy + 1.0);
            double f = (-zx * L - zy * M + N > 0.0) ? -1.0 : 1.0;
            double f_inv_w = f * inv_w;
            double nx = -zx * f_inv_w;
            double ny = -zy * f_inv_w;
            double nz = f_inv_w;
            double n1 = fabs(n_cur);
            double n_out = fabs(n2);
            double Ax = n1 * L, Ay = n1 * M, Az = n1 * N;
            double an = Ax * nx + Ay * ny + Az * nz;
            double disc = an * an - (Ax * Ax + Ay * Ay + Az * Az) + n_out * n_out;
            int is_mir = sys->mirror[k] != 0;
            int tir = (disc < 0.0) && !is_mir;
            double R = sqrt(fmax_nan(disc, 0.0));
            double sk = -an + (is_mir ? R : -R);
            double inv_nout = 1.0 / n_out;
            L = (Ax + sk * nx) * inv_nout;
            M = (Ay + sk * ny) * inv_nout;
            N = (Az + sk * nz) * inv_nout;
            if (tir && stop_on_tir) {
                error = -sys->index[k];
            }
        }
        n_cur = n2;
        if (out_mode == 1) {
            double sg = sys->sign[k];
            double *dst = out_ray + (size_t)k * 7;
            dst[0] = X; dst[1] = Y; dst[2] = zl;
            dst[3] = L * sg; dst[4] = M * sg; dst[5] = N * sg;
            dst[6] = opl;
        } else if (out_mode == 2 && k == last) {
            double sg = sys->sign[k];
            out_ray[0] = X; out_ray[1] = Y; out_ray[2] = zl;
            out_ray[3] = L * sg; out_ray[4] = M * sg; out_ray[5] = N * sg;
            out_ray[6] = opl;
        } else if (out_mode == 3) {
            if (k == 0) {
                double sg = sys->sign[0];
                out_ray[0] = X; out_ray[1] = Y; out_ray[2] = zl;
                out_ray[3] = L * sg; out_ray[4] = M * sg; out_ray[5] = N * sg;
                out_ray[6] = opl;
            }
            if (k == last) {
                double sg = sys->sign[k];
                out_ray[7] = X; out_ray[8] = Y; out_ray[9] = zl;
                out_ray[10] = L * sg; out_ray[11] = M * sg; out_ray[12] = N * sg;
                out_ray[13] = opl;
            }
        }
        if (error != 0) {
            if (out_mode == 1) {
                for (int q = k + 1; q < S; q++) {
                    double *dst = out_ray + (size_t)q * 7;
                    dst[0] = NAN; dst[1] = NAN; dst[2] = NAN;
                    dst[3] = NAN; dst[4] = NAN; dst[5] = NAN; dst[6] = NAN;
                }
            } else if (out_mode == 2 && k < last) {
                for (int q = 0; q < 7; q++) out_ray[q] = NAN;
            } else if (out_mode == 3 && k < last) {
                for (int q = 7; q < 14; q++) out_ray[q] = NAN;
            }
            *out_x = X; *out_y = Y; *out_err = error; *out_vig = vig;
            return;
        }
    }
    *out_x = X; *out_y = Y; *out_err = error; *out_vig = vig;
}

static inline void walk_general(
    const SysView *sys, const TanView *tan, int last, int arrive, int stop_on_tir,
    double X, double Y, double Z, double L, double M, double N,
    double *T, double *scratch,
    int out_mode, double *out_ray, double *out_t_ray,
    double *out_x, double *out_y, int64_t *out_err, int64_t *out_vig
) {
    const int S = sys->S;
    const int P = tan ? tan->P_vars : 0;
    const int has_links = tan ? tan->has_links : 0;
    double *ez = scratch;
    double *ex = scratch + P;
    double *ey = scratch + 2 * P;
    double *ef = scratch + 3 * P;
    double *egx = scratch + 4 * P;
    double *egy = scratch + 5 * P;

    double n_cur = sys->n0;
    double opl = 0.0;
    int64_t error = 0;
    int64_t vig = 0;

    for (int k = 0; k <= last; k++) {
        const double *row = sys->P + (size_t)k * ROW_WIDTH;
        int kind = (int)sys->mode[k];
        double zl;
        if (sys->has_poses) {
            const double *pose = sys->poses + (size_t)k * 12;
            for (int j = 0; j < P; j++) {
                double *tj = T + (size_t)j * TANGENT_WIDTH;
                double dx, dy, dz, dl, dm, dn;
                rot3(pose, tj[0], tj[1], tj[2], &dx, &dy, &dz);
                rot3(pose, tj[3], tj[4], tj[5], &dl, &dm, &dn);
                if (sys->has_dposes) {
                    const double *dp = sys->dposes + ((size_t)k * P + j) * 12;
                    double ax, ay, az, al, am, an;
                    rot3(dp, X, Y, Z, &ax, &ay, &az);
                    rot3(dp, L, M, N, &al, &am, &an);
                    dx += ax + dp[3]; dy += ay + dp[7]; dz += az + dp[11];
                    dl += al; dm += am; dn += an;
                }
                tj[0] = dx; tj[1] = dy; tj[2] = dz;
                tj[3] = dl; tj[4] = dm; tj[5] = dn;
            }
            double nx_, ny_, nz_;
            rot3(pose, X, Y, Z, &nx_, &ny_, &nz_);
            X = nx_ + pose[3]; Y = ny_ + pose[7]; Z = nz_ + pose[11];
            double nl_, nm_, nn_;
            rot3(pose, L, M, N, &nl_, &nm_, &nn_);
            L = nl_; M = nm_; N = nn_;
            zl = Z;
        } else {
            zl = Z - sys->vz[k];
        }

        double t = intersect_eval(kind, row, X, Y, zl, L, M, N);
        if (!isfinite(t)) {
            error = sys->index[k];
            if (out_mode == 1) {
                for (int q = k; q < S; q++) {
                    double *dst = out_ray + (size_t)q * 7;
                    for (int c = 0; c < 7; c++) dst[c] = NAN;
                    if (P > 0 && tan->slot[q] >= 0) {
                        double *tdst = out_t_ray + (size_t)tan->slot[q] * P * TANGENT_WIDTH;
                        for (int c = 0; c < P * TANGENT_WIDTH; c++) tdst[c] = NAN;
                    }
                }
            } else if (out_mode == 2) {
                for (int c = 0; c < 7; c++) out_ray[c] = NAN;
            } else if (out_mode == 3) {
                int start_q = (k == 0) ? 0 : 7;
                for (int c = start_q; c < 14; c++) out_ray[c] = NAN;
            }
            *out_x = out_mode ? X : NAN;
            *out_y = out_mode ? Y : NAN;
            *out_err = error;
            *out_vig = vig;
            return;
        }
        if (k > 0) opl += fabs(n_cur) * t;
        X += t * L;
        Y += t * M;
        zl += t * N;
        Z = sys->has_poses ? zl : (zl + sys->vz[k]);
        const double *ap = sys->AP + (size_t)k * 7;
        if (vig == 0 && ap[0] != 0.0 && clipped_eval(ap, X, Y)) {
            vig = sys->index[k];
        }
        double focal = row[COL_FOCAL];
        int is_lens = (kind == MODE_ANAMORPHIC) || (kind == MODE_PLANE && focal != 0.0);
        double zs = 0.0, zx = 0.0, zy = 0.0;
        if (!is_lens) {
            sag_eval(row, X, Y, &zs, &zx, &zy);
        }
        double ix = (is_lens || kind == MODE_PLANE) ? 0.0 : zx;
        double iy = (is_lens || kind == MODE_PLANE) ? 0.0 : zy;

        if (P > 0) {
            if (has_links) {
                memset(scratch, 0, (size_t)(6 * P) * sizeof(double));
                int64_t lstart = tan->ptr[k], lend = tan->ptr[k + 1];
                for (int64_t link = lstart; link < lend; link++) {
                    int64_t col = tan->lcol[link];
                    if (col < 0) continue;
                    int64_t j = tan->lvar[link];
                    double scale = tan->lmult[link];
                    if (col == COL_FOCAL) {
                        ef[j] += scale;
                    } else if (kind == MODE_ANAMORPHIC && col == COL_POWER_X) {
                        egx[j] += scale;
                    } else if (kind == MODE_ANAMORPHIC && col == COL_POWER_Y) {
                        egy[j] += scale;
                    } else {
                        double dz, dzx, dzy;
                        sag_deriv_eval(row, (int)col, X, Y, zs, zx, zy, &dz, &dzx, &dzy);
                        if (kind != MODE_PLANE) ez[j] += scale * dz;
                        ex[j] += scale * dzx;
                        ey[j] += scale * dzy;
                    }
                }
            }
            double Ft = ix * L + iy * M - N;
            if (fabs(Ft) < 1e-14) Ft = 1e-14;
            double inv_Ft = 1.0 / Ft;
            const double *dvz_k = tan->dvz + (size_t)k * P;
            double abs_ncur = fabs(n_cur);
            for (int j = 0; j < P; j++) {
                double *tj = T + (size_t)j * TANGENT_WIDTH;
                double local = tj[2] - dvz_k[j];
                double ax = tj[0] + t * tj[3];
                double ay = tj[1] + t * tj[4];
                double az = local + t * tj[5];
                double rhs = ix * ax + iy * ay - az;
                if (has_links) rhs += ez[j];
                double dt = -rhs * inv_Ft;
                if (k > 0) tj[6] += abs_ncur * dt;
                tj[0] = ax + L * dt;
                tj[1] = ay + M * dt;
                tj[2] = az + N * dt + dvz_k[j];
            }
        }
        if (arrive && k == last) {
            *out_x = X; *out_y = Y; *out_err = error; *out_vig = vig;
            return;
        }

        double incident_l = L, incident_m = M, incident_n = N;
        double ux = 0.0, uy = 0.0, s_lens = 0.0, w = 0.0;
        double n2 = sys->nafter[k];
        if (is_lens) {
            double px = (kind == MODE_ANAMORPHIC) ? row[COL_POWER_X] : (1.0 / focal);
            double py = (kind == MODE_ANAMORPHIC) ? row[COL_POWER_Y] : (1.0 / focal);
            ux = (n_cur * L / N - X * px) / n2;
            uy = (n_cur * M / N - Y * py) / n2;
            w = sqrt(ux * ux + uy * uy + 1.0);
            s_lens = n2 < 0.0 ? -1.0 : 1.0;
            if (P > 0) {
                double inv_N2 = 1.0 / (N * N);
                double inv_w = 1.0 / w;
                double inv_w2 = inv_w * inv_w;
                double inv_n2 = 1.0 / n2;
                for (int j = 0; j < P; j++) {
                    double *tj = T + (size_t)j * TANGENT_WIDTH;
                    double loc1 = n_cur * (tj[3] * N - L * tj[5]) * inv_N2 - tj[0] * px;
                    double loc2 = n_cur * (tj[4] * N - M * tj[5]) * inv_N2 - tj[1] * py;
                    if (has_links) {
                        loc1 += X * (px * px * ef[j] - egx[j]);
                        loc2 += Y * (py * py * ef[j] - egy[j]);
                    }
                    double dux = loc1 * inv_n2, duy = loc2 * inv_n2;
                    double dw = (ux * dux + uy * duy) * inv_w;
                    tj[3] = s_lens * (dux * inv_w - ux * dw * inv_w2);
                    tj[4] = s_lens * (duy * inv_w - uy * dw * inv_w2);
                    tj[5] = -s_lens * dw * inv_w2;
                }
            }
            L = s_lens * ux / w;
            M = s_lens * uy / w;
            N = s_lens / w;
        } else {
            w = sqrt(zx * zx + zy * zy + 1.0);
            double f = (-zx * L - zy * M + N > 0.0) ? -1.0 : 1.0;
            double inv_w = 1.0 / w;
            double nx = -f * zx * inv_w;
            double ny = -f * zy * inv_w;
            double nz = f * inv_w;
            double n1 = fabs(n_cur);
            double n_out = fabs(n2);
            int is_mir = sys->mirror[k] != 0;
            double root = is_mir ? 1.0 : -1.0;
            double Ax = n1 * L, Ay = n1 * M, Az = n1 * N;
            double an = Ax * nx + Ay * ny + Az * nz;
            double disc = an * an - (Ax * Ax + Ay * Ay + Az * Az) + n_out * n_out;
            int tir = (disc < 0.0) && !is_mir;
            double R = sqrt(fmax_nan(disc, 0.0));
            double sk = -an + root * R;
            if (P > 0) {
                double zxx, zxy, zyy;
                hessian_eval(row, X, Y, zs, zx, zy, &zxx, &zxy, &zyy);
                double inv_w2 = inv_w * inv_w;
                double inv_nout = 1.0 / n_out;
                double inv_R = (R > 0.0) ? (1.0 / R) : 0.0;
                for (int j = 0; j < P; j++) {
                    double *tj = T + (size_t)j * TANGENT_WIDTH;
                    double dx = tj[0], dy = tj[1];
                    double dzx = zxx * dx + zxy * dy;
                    double dzy = zxy * dx + zyy * dy;
                    if (has_links) {
                        dzx += ex[j];
                        dzy += ey[j];
                    }
                    double dw = (zx * dzx + zy * dzy) * inv_w;
                    double dnx = f * (-dzx * inv_w + zx * dw * inv_w2);
                    double dny = f * (-dzy * inv_w + zy * dw * inv_w2);
                    double dnz = -f * dw * inv_w2;
                    double dAx = n1 * tj[3], dAy = n1 * tj[4], dAz = n1 * tj[5];
                    double dan = dAx * nx + Ax * dnx + dAy * ny + Ay * dny + dAz * nz + Az * dnz;
                    double dR = (R > 0.0) ? ((an * dan - Ax * dAx - Ay * dAy - Az * dAz) * inv_R) : 0.0;
                    double ds = -dan + root * dR;
                    tj[3] = (dAx + ds * nx + sk * dnx) * inv_nout;
                    tj[4] = (dAy + ds * ny + sk * dny) * inv_nout;
                    tj[5] = (dAz + ds * nz + sk * dnz) * inv_nout;
                }
            }
            L = (Ax + sk * nx) / n_out;
            M = (Ay + sk * ny) / n_out;
            N = (Az + sk * nz) / n_out;
            if (tir && stop_on_tir) {
                error = -sys->index[k];
            }
        }
        if (P > 0 && has_links) {
            int64_t lstart = tan->ptr[k], lend = tan->ptr[k + 1];
            for (int64_t link = lstart; link < lend; link++) {
                int64_t col = tan->lcol[link];
                if (col != INDEX_BEFORE && col != INDEX_AFTER) continue;
                int64_t j = tan->lvar[link];
                double *tj = T + (size_t)j * TANGENT_WIDTH;
                double dn1 = (col == INDEX_BEFORE) ? tan->lmult[link] : 0.0;
                double dn2 = (col == INDEX_AFTER) ? tan->lmult[link] : 0.0;
                if (k > 0) {
                    tj[6] += copysign(1.0, n_cur) * dn1 * t;
                }
                if (is_lens) {
                    double du = (dn1 * incident_l / incident_n - dn2 * ux) / n2;
                    double dv = (dn1 * incident_m / incident_n - dn2 * uy) / n2;
                    double dw = (ux * du + uy * dv) / w;
                    tj[3] += s_lens * (du / w - ux * dw / (w * w));
                    tj[4] += s_lens * (dv / w - uy * dw / (w * w));
                    tj[5] -= s_lens * dw / (w * w);
                } else if (!sys->mirror[k]) {
                    double fac1 = (dn1 / n_cur) * fabs(n_cur / n2);
                    double fac2 = dn2 / n2;
                    double dl = fac1 * incident_l - fac2 * L;
                    double dm = fac1 * incident_m - fac2 * M;
                    double dn = fac1 * incident_n - fac2 * N;
                    double corr = (L * dl + M * dm + N * dn) / (N - L * zx - M * zy);
                    tj[3] += dl + corr * zx;
                    tj[4] += dm + corr * zy;
                    tj[5] += dn - corr;
                }
            }
        }
        n_cur = n2;
        if (out_mode == 1) {
            double sg = sys->sign[k];
            double *dst = out_ray + (size_t)k * 7;
            dst[0] = X; dst[1] = Y; dst[2] = zl;
            dst[3] = L * sg; dst[4] = M * sg; dst[5] = N * sg;
            dst[6] = opl;
            if (P > 0 && tan->slot[k] >= 0) {
                const double *dvz_k = tan->dvz + (size_t)k * P;
                double *tdst = out_t_ray + (size_t)tan->slot[k] * P * TANGENT_WIDTH;
                for (int j = 0; j < P; j++) {
                    const double *tj = T + (size_t)j * TANGENT_WIDTH;
                    double *oj = tdst + (size_t)j * TANGENT_WIDTH;
                    oj[0] = tj[0];
                    oj[1] = tj[1];
                    oj[2] = tj[2] - dvz_k[j];
                    oj[3] = tj[3] * sg;
                    oj[4] = tj[4] * sg;
                    oj[5] = tj[5] * sg;
                    oj[6] = tj[6];
                }
            }
        } else if (out_mode == 2 && k == last) {
            double sg = sys->sign[k];
            out_ray[0] = X; out_ray[1] = Y; out_ray[2] = zl;
            out_ray[3] = L * sg; out_ray[4] = M * sg; out_ray[5] = N * sg;
            out_ray[6] = opl;
        } else if (out_mode == 3) {
            if (k == 0) {
                double sg = sys->sign[0];
                out_ray[0] = X; out_ray[1] = Y; out_ray[2] = zl;
                out_ray[3] = L * sg; out_ray[4] = M * sg; out_ray[5] = N * sg;
                out_ray[6] = opl;
            }
            if (k == last) {
                double sg = sys->sign[k];
                out_ray[7] = X; out_ray[8] = Y; out_ray[9] = zl;
                out_ray[10] = L * sg; out_ray[11] = M * sg; out_ray[12] = N * sg;
                out_ray[13] = opl;
            }
        }
        if (error != 0) {
            if (out_mode == 1) {
                for (int q = k + 1; q < S; q++) {
                    double *dst = out_ray + (size_t)q * 7;
                    for (int c = 0; c < 7; c++) dst[c] = NAN;
                    if (P > 0 && tan->slot[q] >= 0) {
                        double *tdst = out_t_ray + (size_t)tan->slot[q] * P * TANGENT_WIDTH;
                        for (int c = 0; c < P * TANGENT_WIDTH; c++) tdst[c] = NAN;
                    }
                }
            } else if (out_mode == 2 && k < last) {
                for (int c = 0; c < 7; c++) out_ray[c] = NAN;
            } else if (out_mode == 3 && k < last) {
                for (int c = 7; c < 14; c++) out_ray[c] = NAN;
            }
            *out_x = X; *out_y = Y; *out_err = error; *out_vig = vig;
            return;
        }
    }
    *out_x = X; *out_y = Y; *out_err = error; *out_vig = vig;
}

typedef void (*ChunkFn)(void *ctx, size_t start, size_t end);

typedef struct {
    ChunkFn fn;
    void *ctx;
    size_t total;
    size_t tile;
#ifdef _WIN32
    volatile LONG64 cursor;
#else
    _Atomic size_t cursor;
#endif
} ParallelJob;

#ifdef __APPLE__
static void gcd_worker(void *vjob, size_t worker_idx) {
    (void)worker_idx;
    ParallelJob *job = (ParallelJob *)vjob;
    for (;;) {
        size_t s = atomic_fetch_add_explicit(&job->cursor, job->tile, memory_order_relaxed);
        if (s >= job->total) break;
        size_t e = s + job->tile;
        if (e > job->total) e = job->total;
        job->fn(job->ctx, s, e);
    }
}
#elif defined(_WIN32)
static void win_run_job(ParallelJob *job) {
    for (;;) {
        LONG64 s64 = InterlockedExchangeAdd64(&job->cursor, (LONG64)job->tile);
        if (s64 < 0 || (size_t)s64 >= job->total) break;
        size_t s = (size_t)s64;
        size_t e = s + job->tile;
        if (e > job->total) e = job->total;
        job->fn(job->ctx, s, e);
    }
}

static VOID CALLBACK win_tp_worker(PTP_CALLBACK_INSTANCE inst, PVOID context, PTP_WORK work) {
    (void)inst;
    (void)work;
    win_run_job((ParallelJob *)context);
}

static size_t win_cpu_count(void) {
    static volatile LONG cached = 0;
    LONG n = cached;
    if (n > 0) return (size_t)n;
    SYSTEM_INFO si;
    GetSystemInfo(&si);
    n = (si.dwNumberOfProcessors > 0) ? (LONG)si.dwNumberOfProcessors : 1;
    cached = n;
    return (size_t)n;
}
#else
static void posix_run_job(ParallelJob *job) {
    for (;;) {
        size_t s = atomic_fetch_add_explicit(&job->cursor, job->tile, memory_order_relaxed);
        if (s >= job->total) break;
        size_t e = s + job->tile;
        if (e > job->total) e = job->total;
        job->fn(job->ctx, s, e);
    }
}

#define POSIX_POOL_MAX 7
typedef struct {
    pthread_mutex_t busy_mu;
    pthread_mutex_t mu;
    pthread_cond_t start_cv;
    pthread_cond_t done_cv;
    pthread_t threads[POSIX_POOL_MAX];
    int n_threads;
    pid_t pid;
    uint64_t gen;
    int pending;
    ParallelJob *job;
} PosixPool;

static PosixPool g_pool = {
    .busy_mu = PTHREAD_MUTEX_INITIALIZER,
    .mu = PTHREAD_MUTEX_INITIALIZER,
    .start_cv = PTHREAD_COND_INITIALIZER,
    .done_cv = PTHREAD_COND_INITIALIZER,
    .n_threads = 0,
    .pid = 0,
    .gen = 0,
    .pending = 0,
    .job = NULL,
};

static void *posix_pool_worker(void *arg) {
    (void)arg;
    uint64_t my_gen = 0;
    for (;;) {
        pthread_mutex_lock(&g_pool.mu);
        while (g_pool.gen == my_gen) {
            pthread_cond_wait(&g_pool.start_cv, &g_pool.mu);
        }
        my_gen = g_pool.gen;
        ParallelJob *job = g_pool.job;
        pthread_mutex_unlock(&g_pool.mu);

        if (job) {
            posix_run_job(job);
        }

        pthread_mutex_lock(&g_pool.mu);
        g_pool.pending--;
        if (g_pool.pending == 0) {
            pthread_cond_signal(&g_pool.done_cv);
        }
        pthread_mutex_unlock(&g_pool.mu);
    }
    return NULL;
}

static int posix_pool_ensure(void) {
    pid_t cur = getpid();
    if (g_pool.pid == cur && g_pool.n_threads > 0) {
        return g_pool.n_threads;
    }
    if (g_pool.pid != 0 && g_pool.pid != cur) {
        pthread_mutex_init(&g_pool.mu, NULL);
        pthread_cond_init(&g_pool.start_cv, NULL);
        pthread_cond_init(&g_pool.done_cv, NULL);
        g_pool.n_threads = 0;
        g_pool.gen = 0;
        g_pool.pending = 0;
        g_pool.job = NULL;
    }
    long ncpu = sysconf(_SC_NPROCESSORS_ONLN);
    if (ncpu < 2) {
        g_pool.pid = cur;
        g_pool.n_threads = 0;
        return 0;
    }
    int want = (int)(ncpu - 1);
    if (want > POSIX_POOL_MAX) want = POSIX_POOL_MAX;
    int created = 0;
    for (int i = 0; i < want; i++) {
        if (pthread_create(&g_pool.threads[created], NULL, posix_pool_worker, NULL) == 0) {
            pthread_detach(g_pool.threads[created]);
            created++;
        }
    }
    g_pool.n_threads = created;
    g_pool.pid = cur;
    return created;
}
#endif

static void parallel_for(size_t total, size_t min_chunk, ChunkFn fn, void *ctx) {
    if (total <= min_chunk) {
        fn(ctx, 0, total);
        return;
    }
#ifdef __APPLE__
    size_t max_workers = (total < 1024) ? 4 : 8;
    size_t workers = total / min_chunk;
    if (workers > max_workers) workers = max_workers;
    if (workers < 2) {
        fn(ctx, 0, total);
        return;
    }
    size_t tile = total / (workers * 3);
    if (tile < 8) tile = 8;
    if (tile > 256) tile = 256;
    ParallelJob job;
    job.fn = fn;
    job.ctx = ctx;
    job.total = total;
    job.tile = tile;
    atomic_init(&job.cursor, 0);
    dispatch_apply_f(workers, dispatch_get_global_queue(QOS_CLASS_USER_INTERACTIVE, 0), &job, gcd_worker);
#elif defined(_WIN32)
    size_t ncpu = win_cpu_count();
    size_t max_workers = (total < 1024) ? 4 : 8;
    if (max_workers > ncpu) max_workers = ncpu;
    size_t workers = total / min_chunk;
    if (workers > max_workers) workers = max_workers;
    if (workers < 2) {
        fn(ctx, 0, total);
        return;
    }
    size_t tile = total / (workers * 3);
    if (tile < 8) tile = 8;
    if (tile > 256) tile = 256;
    ParallelJob job;
    job.fn = fn;
    job.ctx = ctx;
    job.total = total;
    job.tile = tile;
    job.cursor = 0;
    PTP_WORK work = CreateThreadpoolWork(win_tp_worker, &job, NULL);
    if (!work) {
        fn(ctx, 0, total);
        return;
    }
    for (size_t i = 1; i < workers; i++) {
        SubmitThreadpoolWork(work);
    }
    win_run_job(&job);
    WaitForThreadpoolWorkCallbacks(work, FALSE);
    CloseThreadpoolWork(work);
#else
    size_t max_workers = (total < 1024) ? 4 : 8;
    size_t workers = total / min_chunk;
    if (workers > max_workers) workers = max_workers;
    if (workers < 2) {
        fn(ctx, 0, total);
        return;
    }
    if (pthread_mutex_trylock(&g_pool.busy_mu) != 0) {
        fn(ctx, 0, total);
        return;
    }
    int avail = posix_pool_ensure();
    if (avail < 1) {
        pthread_mutex_unlock(&g_pool.busy_mu);
        fn(ctx, 0, total);
        return;
    }
    size_t used_workers = (size_t)avail + 1;
    if (used_workers > workers) used_workers = workers;
    size_t tile = total / (used_workers * 3);
    if (tile < 8) tile = 8;
    if (tile > 256) tile = 256;
    ParallelJob job;
    job.fn = fn;
    job.ctx = ctx;
    job.total = total;
    job.tile = tile;
    atomic_init(&job.cursor, 0);
    pthread_mutex_lock(&g_pool.mu);
    g_pool.job = &job;
    g_pool.pending = avail;
    g_pool.gen++;
    pthread_cond_broadcast(&g_pool.start_cv);
    pthread_mutex_unlock(&g_pool.mu);

    posix_run_job(&job);

    pthread_mutex_lock(&g_pool.mu);
    while (g_pool.pending > 0) {
        pthread_cond_wait(&g_pool.done_cv, &g_pool.mu);
    }
    g_pool.job = NULL;
    pthread_mutex_unlock(&g_pool.mu);
    pthread_mutex_unlock(&g_pool.busy_mu);
#endif
}

typedef struct {
    SysView sys;
    TanView tan;
    int last;
    int out_mode;
    const double *x0, *y0, *z0, *d;
    const double *seed;
    double *out;
    double *out_t;
    int64_t *err;
    int64_t *vig;
} TraceCtx;

#define PKT 8

static inline int sys_is_packet_eligible(const SysView *sys, int last) {
    if (sys->has_poses) return 0;
    for (int k = 0; k <= last; k++) {
        int m = (int)sys->mode[k];
        const double *row = sys->P + (size_t)k * ROW_WIDTH;
        if (m == MODE_CONIC) {
            if (row[COL_HAS_EVEN] != 0.0 || row[COL_HAS_XY] != 0.0 ||
                row[COL_CX] != row[COL_CY] || row[COL_KX] != row[COL_KY]) return 0;
        } else if (m == MODE_ASPHERE) {
            if (row[COL_HAS_XY] != 0.0 || row[COL_CX] != row[COL_CY] || row[COL_KX] != row[COL_KY]) return 0;
        } else if (m == MODE_PLANE) {
            if (row[COL_FOCAL] != 0.0 || row[COL_HAS_EVEN] != 0.0 || row[COL_HAS_XY] != 0.0 ||
                row[COL_CX] != 0.0 || row[COL_CY] != 0.0) return 0;
        } else {
            return 0;
        }
        if (sys->AP[(size_t)k * 7] != 0.0 && (int)sys->AP[(size_t)k * 7] != 1 && (int)sys->AP[(size_t)k * 7] != 10) {
            return 0;
        }
    }
    return 1;
}

static void walk_packet8_coaxial(
    const SysView *sys, int last, int out_mode,
    const double *x0, const double *y0, const double *z0, const double *d,
    double *out, int64_t *err, int64_t *vig, size_t base
) {
    double X[PKT], Y[PKT], Z[PKT], L[PKT], M[PKT], N[PKT], OPL[PKT];
    int64_t V[PKT];
    for (int w = 0; w < PKT; w++) {
        size_t i = base + (size_t)w;
        X[w] = x0[i]; Y[w] = y0[i]; Z[w] = z0[i];
        L[w] = d[i * 3]; M[w] = d[i * 3 + 1]; N[w] = d[i * 3 + 2];
        OPL[w] = 0.0;
        V[w] = 0;
    }
    double n_cur = sys->n0;
    const int S = sys->S;
    const size_t stride = (out_mode == 1) ? (size_t)S * 7 : (out_mode == 2 ? 7 : 14);
    int fallback_mask = 0;

    for (int k = 0; k <= last; k++) {
        const double *row = sys->P + (size_t)k * ROW_WIDTH;
        const int kind = (int)sys->mode[k];
        const double vzk = sys->vz[k];
        const double n1 = fabs(n_cur);
        const double n2 = sys->nafter[k];
        const double n_out = fabs(n2);
        const double inv_nout = 1.0 / n_out;
        const int is_mir = sys->mirror[k] != 0;
        const double root = is_mir ? 1.0 : -1.0;
        const double sg = sys->sign[k];
        const double c = row[COL_CY];
        const double kcon = row[COL_KY];
        const double opk = 1.0 + kcon;
        const double a_con = opk * c * c;
        const double *ap = sys->AP + (size_t)k * 7;
        const int ap_code = (int)ap[0];

        double ZL[PKT], ZX[PKT], ZY[PKT];

        if (kind == MODE_PLANE) {
            for (int w = 0; w < PKT; w++) {
                double zl = Z[w] - vzk;
                double t = -zl / N[w];
                if (!isfinite(t)) { fallback_mask |= (1 << w); continue; }
                if (k > 0) OPL[w] += n1 * t;
                X[w] += t * L[w];
                Y[w] += t * M[w];
                ZL[w] = 0.0;
                Z[w] = vzk;
                ZX[w] = 0.0; ZY[w] = 0.0;
            }
        } else if (kind == MODE_CONIC) {
            for (int w = 0; w < PKT; w++) {
                double zl = Z[w] - vzk;
                double t1 = -zl / N[w];
                double x = X[w] + t1 * L[w];
                double y = Y[w] + t1 * M[w];
                double A = c * (L[w] * L[w] + M[w] * M[w] + opk * N[w] * N[w]);
                double B = c * (x * L[w] + y * M[w]) - N[w];
                double C = c * (x * x + y * y);
                double disc = B * B - A * C;
                if (!(disc >= 0.0)) { fallback_mask |= (1 << w); continue; }
                double den = B + copysign(sqrt(disc), B);
                double t2 = -C / den;
                double t = t1 + t2;
                if (!isfinite(t) || (1.0 - opk * c * (t2 * N[w])) < -1e-12) { fallback_mask |= (1 << w); continue; }
                if (k > 0) OPL[w] += n1 * t;
                X[w] += t * L[w];
                Y[w] += t * M[w];
                ZL[w] = zl + t * N[w];
                Z[w] = ZL[w] + vzk;
                double rad = 1.0 - a_con * (X[w] * X[w] + Y[w] * Y[w]);
                if (rad > 0.0) {
                    double fac = c / sqrt(rad);
                    ZX[w] = X[w] * fac;
                    ZY[w] = Y[w] * fac;
                } else {
                    ZX[w] = 0.0; ZY[w] = 0.0;
                }
            }
        } else {
            int max_i = 0;
            for (int i = 8; i >= 1; i--) {
                if (row[COL_EVEN + i - 1] != 0.0) { max_i = i; break; }
            }
            for (int w = 0; w < PKT; w++) {
                double zl = Z[w] - vzk;
                double t, zs, zx, zy;
                double t0;
                if (!conic_intersect(c, kcon, X[w], Y[w], zl, L[w], M[w], N[w], &t0) || !isfinite(t0)) {
                    fallback_mask |= (1 << w);
                    continue;
                }
                double T = t0;
                int ok = 0;
                for (int it = 0; it < 30; it++) {
                    double x = X[w] + T * L[w], y = Y[w] + T * M[w];
                    double r2 = x * x + y * y;
                    double rad = 1.0 - a_con * r2;
                    double Sr = sqrt(rad > 0.0 ? rad : 0.0);
                    double z = (c * r2) / (1.0 + Sr);
                    double g = (Sr > 0.0) ? (c / Sr) : 0.0;
                    if (max_i > 0) {
                        double f = 0.0, f1 = 0.0;
                        for (int i = max_i; i >= 1; i--) {
                            double al = row[COL_EVEN + i - 1];
                            f = (f + al) * r2;
                            f1 = f1 * r2 + (double)i * al;
                        }
                        z += f;
                        g += 2.0 * f1;
                    }
                    zx = g * x; zy = g * y;
                    double dt = -(z - (zl + T * N[w])) / (zx * L[w] + zy * M[w] - N[w]);
                    T += dt;
                    if (isfinite(dt) && fabs(dt) < 1e-14 * fmax_nan(1.0, fabs(T))) {
                        ok = 1;
                        break;
                    }
                }
                if (!ok) { fallback_mask |= (1 << w); continue; }
                t = T;
                if (k > 0) OPL[w] += n1 * t;
                X[w] += t * L[w];
                Y[w] += t * M[w];
                ZL[w] = zl + t * N[w];
                Z[w] = ZL[w] + vzk;
                double r2f = X[w] * X[w] + Y[w] * Y[w];
                double radf = 1.0 - a_con * r2f;
                double Srf = sqrt(radf > 0.0 ? radf : 0.0);
                double gf = (Srf > 0.0) ? (c / Srf) : 0.0;
                if (max_i > 0) {
                    double f1f = 0.0;
                    for (int i = max_i; i >= 1; i--) {
                        f1f = f1f * r2f + (double)i * row[COL_EVEN + i - 1];
                    }
                    gf += 2.0 * f1f;
                }
                ZX[w] = gf * X[w];
                ZY[w] = gf * Y[w];
                (void)zs;
            }
        }

        if (ap_code != 0) {
            double ap_dx = ap[3], ap_dy = ap[4], ap_min2 = ap[1] * ap[1], ap_max2 = ap[2] * ap[2];
            double ap_r2 = ap[5] * ap[5], ap_eps = ap[6];
            int64_t surf_idx = sys->index[k];
            for (int w = 0; w < PKT; w++) {
                if (V[w] == 0) {
                    double ddx = X[w] - ap_dx, ddy = Y[w] - ap_dy;
                    double r2 = (ddx * ddx + ddy * ddy) * ap_eps;
                    if (ap_code == 1) {
                        if (r2 > ap_max2 || r2 < ap_min2) V[w] = surf_idx;
                    } else {
                        if (0.0 < ap_r2 && ap_r2 < r2) V[w] = surf_idx;
                    }
                }
            }
        }

        for (int w = 0; w < PKT; w++) {
            double zx = ZX[w], zy = ZY[w];
            double inv_w = 1.0 / sqrt(zx * zx + zy * zy + 1.0);
            double f = (-zx * L[w] - zy * M[w] + N[w] > 0.0) ? -1.0 : 1.0;
            double f_inv_w = f * inv_w;
            double nx = -zx * f_inv_w;
            double ny = -zy * f_inv_w;
            double nz = f_inv_w;
            double Ax = n1 * L[w], Ay = n1 * M[w], Az = n1 * N[w];
            double an = Ax * nx + Ay * ny + Az * nz;
            double disc = an * an - (Ax * Ax + Ay * Ay + Az * Az) + n_out * n_out;
            if (disc < 0.0 && !is_mir) {
                fallback_mask |= (1 << w);
                continue;
            }
            double R = sqrt(disc > 0.0 ? disc : 0.0);
            double sk = -an + root * R;
            L[w] = (Ax + sk * nx) * inv_nout;
            M[w] = (Ay + sk * ny) * inv_nout;
            N[w] = (Az + sk * nz) * inv_nout;
        }

        if (out_mode == 1) {
            for (int w = 0; w < PKT; w++) {
                double *dst = out + (base + (size_t)w) * stride + (size_t)k * 7;
                dst[0] = X[w]; dst[1] = Y[w]; dst[2] = ZL[w];
                dst[3] = L[w] * sg; dst[4] = M[w] * sg; dst[5] = N[w] * sg;
                dst[6] = OPL[w];
            }
        } else if (out_mode == 2 && k == last) {
            for (int w = 0; w < PKT; w++) {
                double *dst = out + (base + (size_t)w) * 7;
                dst[0] = X[w]; dst[1] = Y[w]; dst[2] = ZL[w];
                dst[3] = L[w] * sg; dst[4] = M[w] * sg; dst[5] = N[w] * sg;
                dst[6] = OPL[w];
            }
        } else if (out_mode == 3) {
            if (k == 0) {
                for (int w = 0; w < PKT; w++) {
                    double *dst = out + (base + (size_t)w) * 14;
                    dst[0] = X[w]; dst[1] = Y[w]; dst[2] = ZL[w];
                    dst[3] = L[w] * sg; dst[4] = M[w] * sg; dst[5] = N[w] * sg;
                    dst[6] = OPL[w];
                }
            }
            if (k == last) {
                for (int w = 0; w < PKT; w++) {
                    double *dst = out + (base + (size_t)w) * 14 + 7;
                    dst[0] = X[w]; dst[1] = Y[w]; dst[2] = ZL[w];
                    dst[3] = L[w] * sg; dst[4] = M[w] * sg; dst[5] = N[w] * sg;
                    dst[6] = OPL[w];
                }
            }
        }
        n_cur = n2;
    }

    for (int w = 0; w < PKT; w++) {
        size_t i = base + (size_t)w;
        if (fallback_mask & (1 << w)) {
            double ox, oy;
            walk_plain_coaxial(
                sys, last, 0, 1,
                x0[i], y0[i], z0[i], d[i * 3], d[i * 3 + 1], d[i * 3 + 2],
                out_mode, out + i * stride, &ox, &oy, &err[i], &vig[i]
            );
        } else {
            err[i] = 0;
            vig[i] = V[w];
        }
    }
}

static inline int sys_is_coaxial_ad_eligible(const SysView *sys, int last) {
    if (sys->has_poses) return 0;
    for (int k = 0; k <= last; k++) {
        int m = (int)sys->mode[k];
        if (m != MODE_PLANE && m != MODE_CONIC && m != MODE_ASPHERE) return 0;
        const double *row = sys->P + (size_t)k * ROW_WIDTH;
        if (row[COL_FOCAL] != 0.0 || row[COL_HAS_XY] != 0.0) return 0;
    }
    return 1;
}

static void walk_coaxial_ad(
    const SysView *sys, const TanView *tan, int last,
    double x0, double y0, double z0, double l0, double m0, double n0_dir,
    const double *seed_x, const double *seed_y, const double *seed_z,
    const double *seed_l, const double *seed_m, const double *seed_n, const double *seed_opl,
    const int *hi_k,
    int write_out, double *out_ray, double *out_t_ray,
    int64_t *out_err, int64_t *out_vig
) {
    const int S = sys->S;
    const int P = tan->P_vars;
    const int has_links = tan->has_links;
    double X = x0, Y = y0, Z = z0;
    double L = l0, M = m0, N = n0_dir;
    double opl = 0.0;
    double n_cur = sys->n0;
    int64_t error = 0, vig = 0;

    double s_Tx[64], s_Ty[64], s_Tz[64], s_Tl[64], s_Tm[64], s_Tn[64], s_Topl[64];
    double *Tx = s_Tx, *Ty = s_Ty, *Tz = s_Tz, *Tl = s_Tl, *Tm = s_Tm, *Tn = s_Tn, *Topl = s_Topl;
    double *heap_T = NULL;
    if (P > 64) {
        heap_T = (double *)malloc((size_t)P * 7 * sizeof(double));
        Tx = heap_T; Ty = Tx + P; Tz = Ty + P;
        Tl = Tz + P; Tm = Tl + P; Tn = Tm + P; Topl = Tn + P;
    }
    memcpy(Tx, seed_x, (size_t)P * sizeof(double));
    memcpy(Ty, seed_y, (size_t)P * sizeof(double));
    memcpy(Tz, seed_z, (size_t)P * sizeof(double));
    memcpy(Tl, seed_l, (size_t)P * sizeof(double));
    memcpy(Tm, seed_m, (size_t)P * sizeof(double));
    memcpy(Tn, seed_n, (size_t)P * sizeof(double));
    memcpy(Topl, seed_opl, (size_t)P * sizeof(double));

    int sp_j_stack[64];
    double sp_ex_stack[64], sp_ey_stack[64];

    for (int k = 0; k <= last; k++) {
        const double *row = sys->P + (size_t)k * ROW_WIDTH;
        const int kind = (int)sys->mode[k];
        const double vzk = sys->vz[k];
        double zl = Z - vzk;
        double t = intersect_eval(kind, row, X, Y, zl, L, M, N);
        if (!isfinite(t)) {
            error = sys->index[k];
            for (int q = k; q < S; q++) {
                if (write_out) {
                    double *dst = out_ray + (size_t)q * 7;
                    for (int c = 0; c < 7; c++) dst[c] = NAN;
                }
                if (tan->slot[q] >= 0) {
                    double *tdst = out_t_ray + (size_t)tan->slot[q] * P * TANGENT_WIDTH;
                    for (int c = 0; c < P * TANGENT_WIDTH; c++) tdst[c] = NAN;
                }
            }
            if (heap_T) free(heap_T);
            *out_err = error; *out_vig = vig;
            return;
        }
        const double abs_ncur = fabs(n_cur);
        if (k > 0) opl += abs_ncur * t;
        X += t * L;
        Y += t * M;
        zl += t * N;
        Z = zl + vzk;

        const double *ap = sys->AP + (size_t)k * 7;
        if (vig == 0 && ap[0] != 0.0 && clipped_eval(ap, X, Y)) {
            vig = sys->index[k];
        }

        const double cx = row[COL_CX], cy = row[COL_CY];
        const double kx = row[COL_KX], ky = row[COL_KY];
        const int has_even = (row[COL_HAS_EVEN] != 0.0);
        const int flat_plane = (kind == MODE_PLANE && !has_even && cx == 0.0 && cy == 0.0);

        double Srad = 1.0, Q = 2.0, inv_Q = 0.5;
        double bz = 0.0, bzx = 0.0, bzy = 0.0;
        double Sx = 0.0, Sy = 0.0;
        double zx = 0.0, zy = 0.0, zxx = 0.0, zxy = 0.0, zyy = 0.0;
        double r2 = X * X + Y * Y;
        double r2_pow[9];
        r2_pow[0] = 1.0;

        if (!flat_plane) {
            double a = (1.0 + kx) * cx * cx;
            double b = (1.0 + ky) * cy * cy;
            double x2 = X * X, y2 = Y * Y;
            Srad = sqrt(fmax_nan(1.0 - a * x2 - b * y2, 0.0));
            Q = 1.0 + Srad;
            inv_Q = 1.0 / Q;
            bz = (cx * x2 + cy * y2) * inv_Q;
            if (Srad > 0.0) {
                double inv_S = 1.0 / Srad;
                double inv_SQ = inv_S * inv_Q;
                double inv_S3 = inv_S * inv_S * inv_S;
                bzx = X * (2.0 * cx * inv_Q + bz * a * inv_SQ);
                bzy = Y * (2.0 * cy * inv_Q + bz * b * inv_SQ);
                Sx = -a * X * inv_S;
                Sy = -b * Y * inv_S;
                double Sxx = -a * inv_S - a * a * x2 * inv_S3;
                double Sxy = -a * b * X * Y * inv_S3;
                double Syy = -b * inv_S - b * b * y2 * inv_S3;
                zxx = (2.0 * cx - 2.0 * bzx * Sx - bz * Sxx) * inv_Q;
                zxy = (-bzy * Sx - bz * Sxy - bzx * Sy) * inv_Q;
                zyy = (2.0 * cy - 2.0 * bzy * Sy - bz * Syy) * inv_Q;
            } else {
                zxx = 2.0 * cx * inv_Q;
                zxy = 0.0;
                zyy = 2.0 * cy * inv_Q;
            }
            zx = bzx; zy = bzy;
            if (has_even) {
                double f1 = 0.0, f2 = 0.0;
                double power = 1.0, lower = 0.0;
                for (int i = 1; i <= 8; i++) {
                    r2_pow[i] = power * r2;
                    double alpha = row[COL_EVEN + i - 1];
                    if (alpha != 0.0) {
                        f1 += (double)i * alpha * power;
                        f2 += (double)(i * (i - 1)) * alpha * lower;
                    }
                    lower = power;
                    power = r2_pow[i];
                }
                zx += 2.0 * X * f1;
                zy += 2.0 * Y * f1;
                zxx += 2.0 * f1 + 4.0 * x2 * f2;
                zxy += 4.0 * X * Y * f2;
                zyy += 2.0 * f1 + 4.0 * y2 * f2;
            }
        }
        double ix = (kind == MODE_PLANE) ? 0.0 : zx;
        double iy = (kind == MODE_PLANE) ? 0.0 : zy;

        double Ft = ix * L + iy * M - N;
        if (fabs(Ft) < 1e-14) Ft = 1e-14;
        const double inv_Ft = 1.0 / Ft;
        const double *dvz_k = tan->dvz + (size_t)k * P;
        const int Pk = hi_k ? hi_k[k] : P;

        for (int j = 0; j < Pk; j++) {
            double dvz = dvz_k[j];
            double ax = Tx[j] + t * Tl[j];
            double ay = Ty[j] + t * Tm[j];
            double az = (Tz[j] - dvz) + t * Tn[j];
            double dt = -(ix * ax + iy * ay - az) * inv_Ft;
            if (k > 0) Topl[j] += abs_ncur * dt;
            Tx[j] = ax + L * dt;
            Ty[j] = ay + M * dt;
            Tz[j] = az + N * dt + dvz;
        }

        int n_sp = 0;
        int *sp_j = sp_j_stack;
        double *sp_ex = sp_ex_stack, *sp_ey = sp_ey_stack;
        int64_t lstart = has_links ? tan->ptr[k] : 0;
        int64_t lend = has_links ? tan->ptr[k + 1] : 0;
        if (lend - lstart > 64) {
            sp_j = (int *)malloc((size_t)(lend - lstart) * sizeof(int));
            sp_ex = (double *)malloc((size_t)(lend - lstart) * sizeof(double));
            sp_ey = (double *)malloc((size_t)(lend - lstart) * sizeof(double));
        }
        if (has_links && lstart < lend) {
            if (!has_even) {
                for (int i = 1; i <= 8; i++) r2_pow[i] = r2_pow[i - 1] * r2;
            }
            const double x2 = X * X, y2 = Y * Y;
            const double a = (1.0 + kx) * cx * cx, b = (1.0 + ky) * cy * cy;
            const double inv_S = (Srad > 0.0) ? (1.0 / Srad) : 0.0;
            const double inv_S2 = inv_S * inv_S;
            for (int64_t link = lstart; link < lend; link++) {
                int64_t col = tan->lcol[link];
                if (col < 0) continue;
                int j = (int)tan->lvar[link];
                double scale = tan->lmult[link];
                double dz = 0.0, dzx = 0.0, dzy = 0.0;
                if (col >= COL_EVEN) {
                    int ei = (int)(col - COL_EVEN + 1);
                    double lower = r2_pow[ei - 1];
                    dz = r2_pow[ei];
                    dzx = 2.0 * (double)ei * lower * X;
                    dzy = 2.0 * (double)ei * lower * Y;
                } else {
                    double dU = 0.0, da = 0.0, db = 0.0, dcx = 0.0, dcy = 0.0;
                    if (col == COL_CX) { dU = x2; da = 2.0 * (1.0 + kx) * cx; dcx = 1.0; }
                    else if (col == COL_CY) { dU = y2; db = 2.0 * (1.0 + ky) * cy; dcy = 1.0; }
                    else if (col == COL_KX) { da = cx * cx; }
                    else { db = cy * cy; }
                    if (Srad > 0.0) {
                        double dS = -(da * x2 + db * y2) * (0.5 * inv_S);
                        double dSx = -da * X * inv_S + a * X * dS * inv_S2;
                        double dSy = -db * Y * inv_S + b * Y * dS * inv_S2;
                        dz = (dU - bz * dS) * inv_Q;
                        dzx = (2.0 * dcx * X - dz * Sx - bz * dSx - bzx * dS) * inv_Q;
                        dzy = (2.0 * dcy * Y - dz * Sy - bz * dSy - bzy * dS) * inv_Q;
                    } else {
                        dz = dU * inv_Q;
                    }
                }
                if (kind != MODE_PLANE && dz != 0.0) {
                    double ddt = -(scale * dz) * inv_Ft;
                    if (k > 0) Topl[j] += abs_ncur * ddt;
                    Tx[j] += L * ddt;
                    Ty[j] += M * ddt;
                    Tz[j] += N * ddt;
                }
                if (dzx != 0.0 || dzy != 0.0) {
                    sp_j[n_sp] = j;
                    sp_ex[n_sp] = scale * dzx;
                    sp_ey[n_sp] = scale * dzy;
                    n_sp++;
                }
            }
        }

        const double incident_l = L, incident_m = M, incident_n = N;
        const double n2 = sys->nafter[k];
        const double inv_w = 1.0 / sqrt(zx * zx + zy * zy + 1.0);
        const double inv_w2 = inv_w * inv_w;
        const double inv_w3 = inv_w * inv_w2;
        const double f = (-zx * L - zy * M + N > 0.0) ? -1.0 : 1.0;
        const double nx = -f * zx * inv_w;
        const double ny = -f * zy * inv_w;
        const double nz = f * inv_w;
        const double n1 = abs_ncur;
        const double n_out = fabs(n2);
        const double inv_nout = 1.0 / n_out;
        const int is_mir = sys->mirror[k] != 0;
        const double root = is_mir ? 1.0 : -1.0;
        const double Ax = n1 * L, Ay = n1 * M, Az = n1 * N;
        const double an = Ax * nx + Ay * ny + Az * nz;
        const double disc = an * an - (Ax * Ax + Ay * Ay + Az * Az) + n_out * n_out;
        const int tir = (disc < 0.0) && !is_mir;
        const double R = sqrt(fmax_nan(disc, 0.0));
        const double sk = -an + root * R;
        const double inv_R = (R > 0.0) ? (1.0 / R) : 0.0;

        const double alpha = an * inv_R;
        const double beta = n1 * inv_R;
        const double gamma = -1.0 + root * alpha;
        const double delta = -root * beta;
        const double qx = (gamma * n1 * nx + delta * Ax) * inv_nout;
        const double qy = (gamma * n1 * ny + delta * Ay) * inv_nout;
        const double qz = (gamma * n1 * nz + delta * Az) * inv_nout;
        const double r_n = n1 * inv_nout;

        const double Pxx = f * (-inv_w + zx * zx * inv_w3);
        const double Pxy = f * (zx * zy * inv_w3);
        const double Pyy = f * (-inv_w + zy * zy * inv_w3);
        const double Pzx = -f * zx * inv_w3;
        const double Pzy = -f * zy * inv_w3;
        const double gx = Ax * Pxx + Ay * Pxy + Az * Pzx;
        const double gy = Ax * Pxy + Ay * Pyy + Az * Pzy;
        const double A00 = inv_nout * (gamma * gx * nx + sk * Pxx);
        const double A01 = inv_nout * (gamma * gy * nx + sk * Pxy);
        const double A10 = inv_nout * (gamma * gx * ny + sk * Pxy);
        const double A11 = inv_nout * (gamma * gy * ny + sk * Pyy);
        const double A20 = inv_nout * (gamma * gx * nz + sk * Pzx);
        const double A21 = inv_nout * (gamma * gy * nz + sk * Pzy);

        if (flat_plane) {
            for (int j = 0; j < Pk; j++) {
                double dl = Tl[j], dm = Tm[j], dn = Tn[j];
                double ds_d = qx * dl + qy * dm + qz * dn;
                Tl[j] = r_n * dl + ds_d * nx;
                Tm[j] = r_n * dm + ds_d * ny;
                Tn[j] = r_n * dn + ds_d * nz;
            }
        } else {
            const double C00 = A00 * zxx + A01 * zxy;
            const double C01 = A00 * zxy + A01 * zyy;
            const double C10 = A10 * zxx + A11 * zxy;
            const double C11 = A10 * zxy + A11 * zyy;
            const double C20 = A20 * zxx + A21 * zxy;
            const double C21 = A20 * zxy + A21 * zyy;
            for (int j = 0; j < Pk; j++) {
                double dx = Tx[j], dy = Ty[j];
                double dl = Tl[j], dm = Tm[j], dn = Tn[j];
                double ds_d = qx * dl + qy * dm + qz * dn;
                Tl[j] = r_n * dl + ds_d * nx + C00 * dx + C01 * dy;
                Tm[j] = r_n * dm + ds_d * ny + C10 * dx + C11 * dy;
                Tn[j] = r_n * dn + ds_d * nz + C20 * dx + C21 * dy;
            }
        }
        for (int m = 0; m < n_sp; m++) {
            int j = sp_j[m];
            double exv = sp_ex[m], eyv = sp_ey[m];
            Tl[j] += A00 * exv + A01 * eyv;
            Tm[j] += A10 * exv + A11 * eyv;
            Tn[j] += A20 * exv + A21 * eyv;
        }
        if (sp_j != sp_j_stack) {
            free(sp_j); free(sp_ex); free(sp_ey);
        }

        L = (Ax + sk * nx) * inv_nout;
        M = (Ay + sk * ny) * inv_nout;
        N = (Az + sk * nz) * inv_nout;
        if (tir) error = -sys->index[k];

        if (has_links && lstart < lend) {
            for (int64_t link = lstart; link < lend; link++) {
                int64_t col = tan->lcol[link];
                if (col != INDEX_BEFORE && col != INDEX_AFTER) continue;
                int j = (int)tan->lvar[link];
                double dn1 = (col == INDEX_BEFORE) ? tan->lmult[link] : 0.0;
                double dn2 = (col == INDEX_AFTER) ? tan->lmult[link] : 0.0;
                if (k > 0) Topl[j] += copysign(1.0, n_cur) * dn1 * t;
                if (!is_mir) {
                    double fac1 = (dn1 / n_cur) * fabs(n_cur / n2);
                    double fac2 = dn2 / n2;
                    double dl = fac1 * incident_l - fac2 * L;
                    double dm = fac1 * incident_m - fac2 * M;
                    double dn = fac1 * incident_n - fac2 * N;
                    double corr = (L * dl + M * dm + N * dn) / (N - L * zx - M * zy);
                    Tl[j] += dl + corr * zx;
                    Tm[j] += dm + corr * zy;
                    Tn[j] += dn - corr;
                }
            }
        }
        n_cur = n2;

        if (write_out) {
            double sg = sys->sign[k];
            double *dst = out_ray + (size_t)k * 7;
            dst[0] = X; dst[1] = Y; dst[2] = zl;
            dst[3] = L * sg; dst[4] = M * sg; dst[5] = N * sg;
            dst[6] = opl;
        }
        if (tan->slot[k] >= 0) {
            double sg = sys->sign[k];
            double *tdst = out_t_ray + (size_t)tan->slot[k] * P * TANGENT_WIDTH;
            for (int j = 0; j < P; j++) {
                double *oj = tdst + (size_t)j * TANGENT_WIDTH;
                oj[0] = Tx[j];
                oj[1] = Ty[j];
                oj[2] = Tz[j] - dvz_k[j];
                oj[3] = Tl[j] * sg;
                oj[4] = Tm[j] * sg;
                oj[5] = Tn[j] * sg;
                oj[6] = Topl[j];
            }
        }
        if (error != 0) {
            for (int q = k + 1; q < S; q++) {
                if (write_out) {
                    double *dst = out_ray + (size_t)q * 7;
                    for (int c = 0; c < 7; c++) dst[c] = NAN;
                }
                if (tan->slot[q] >= 0) {
                    double *tdst = out_t_ray + (size_t)tan->slot[q] * P * TANGENT_WIDTH;
                    for (int c = 0; c < P * TANGENT_WIDTH; c++) tdst[c] = NAN;
                }
            }
            if (heap_T) free(heap_T);
            *out_err = error; *out_vig = vig;
            return;
        }
    }
    if (heap_T) free(heap_T);
    *out_err = error; *out_vig = vig;
}

static void trace_chunk(void *vctx, size_t start, size_t end) {
    const TraceCtx *c = (const TraceCtx *)vctx;
    const int P = c->tan.P_vars;
    const int S = c->sys.S;
    if (P == 0 && !c->sys.has_poses) {
        size_t stride = (c->out_mode == 1) ? (size_t)S * 7 : (c->out_mode == 2 ? 7 : 14);
        size_t i = start;
        if (end - start >= PKT && sys_is_packet_eligible(&c->sys, c->last)) {
            for (; i + PKT <= end; i += PKT) {
                walk_packet8_coaxial(
                    &c->sys, c->last, c->out_mode,
                    c->x0, c->y0, c->z0, c->d,
                    c->out, c->err, c->vig, i
                );
            }
        }
        for (; i < end; i++) {
            double ox, oy;
            walk_plain_coaxial(
                &c->sys, c->last, 0, 1,
                c->x0[i], c->y0[i], c->z0[i],
                c->d[i * 3], c->d[i * 3 + 1], c->d[i * 3 + 2],
                c->out_mode, c->out + i * stride,
                &ox, &oy, &c->err[i], &c->vig[i]
            );
        }
        return;
    }
    if (P > 0 && sys_is_coaxial_ad_eligible(&c->sys, c->last)) {
        double sx_s[64], sy_s[64], sz_s[64], sl_s[64], sm_s[64], sn_s[64], so_s[64];
        double *sx = sx_s, *sy = sy_s, *sz = sz_s, *sl = sl_s, *sm = sm_s, *sn = sn_s, *so = so_s;
        double *hbuf = NULL;
        if (P > 64) {
            hbuf = (double *)malloc((size_t)P * 7 * sizeof(double));
            sx = hbuf; sy = sx + P; sz = sy + P; sl = sz + P; sm = sl + P; sn = sm + P; so = sn + P;
        }
        size_t out_stride = (size_t)S * 7;
        size_t t_stride = (size_t)c->tan.n_slots * P * TANGENT_WIDTH;
        for (size_t i = start; i < end; i++) {
            const double *sd = c->seed + i * (size_t)P * TANGENT_WIDTH;
            for (int j = 0; j < P; j++) {
                sx[j] = sd[(size_t)j * TANGENT_WIDTH + 0];
                sy[j] = sd[(size_t)j * TANGENT_WIDTH + 1];
                sz[j] = sd[(size_t)j * TANGENT_WIDTH + 2];
                sl[j] = sd[(size_t)j * TANGENT_WIDTH + 3];
                sm[j] = sd[(size_t)j * TANGENT_WIDTH + 4];
                sn[j] = sd[(size_t)j * TANGENT_WIDTH + 5];
                so[j] = sd[(size_t)j * TANGENT_WIDTH + 6];
            }
            walk_coaxial_ad(
                &c->sys, &c->tan, c->last,
                c->x0[i], c->y0[i], c->z0[i],
                c->d[i * 3], c->d[i * 3 + 1], c->d[i * 3 + 2],
                sx, sy, sz, sl, sm, sn, so, NULL,
                1, c->out + i * out_stride, c->out_t + i * t_stride,
                &c->err[i], &c->vig[i]
            );
        }
        if (hbuf) free(hbuf);
        return;
    }
    double stack_T[64 * TANGENT_WIDTH];
    double stack_scratch[64 * 6];
    double *T = (P <= 64) ? stack_T : (double *)malloc((size_t)P * TANGENT_WIDTH * sizeof(double));
    double *scratch = (P <= 64) ? stack_scratch : (double *)malloc((size_t)P * 6 * sizeof(double));
    size_t out_stride = (c->out_mode == 1) ? (size_t)S * 7 : (c->out_mode == 2 ? 7 : 14);
    size_t t_stride = (size_t)c->tan.n_slots * P * TANGENT_WIDTH;
    for (size_t i = start; i < end; i++) {
        if (P > 0) {
            memcpy(T, c->seed + i * (size_t)P * TANGENT_WIDTH, (size_t)P * TANGENT_WIDTH * sizeof(double));
        }
        double ox, oy;
        walk_general(
            &c->sys, P > 0 ? &c->tan : NULL, c->last, 0, 1,
            c->x0[i], c->y0[i], c->z0[i],
            c->d[i * 3], c->d[i * 3 + 1], c->d[i * 3 + 2],
            T, scratch,
            c->out_mode, c->out + i * out_stride, P > 0 ? (c->out_t + i * t_stride) : NULL,
            &ox, &oy, &c->err[i], &c->vig[i]
        );
    }
    if (P > 64) {
        free(T);
        free(scratch);
    }
}

static inline void aim_pos_one(const SysView *sys, int stop,
                               double x0, double y0, double z0,
                               double l, double m, double n,
                               double tx, double ty, double cap,
                               double *ox, double *oy) {
    double T[2 * TANGENT_WIDTH];
    double scratch[2 * 6];
    double dvz_zero[512];
    int64_t ptr_zero[257];
    int S = sys->S;
    double *dvz = (S <= 256) ? dvz_zero : (double *)calloc((size_t)S * 2, sizeof(double));
    if (S <= 256) memset(dvz_zero, 0, (size_t)S * 2 * sizeof(double));
    int64_t *ptr = (S <= 256) ? ptr_zero : (int64_t *)calloc((size_t)(S + 1), sizeof(int64_t));
    if (S <= 256) memset(ptr_zero, 0, (size_t)(S + 1) * sizeof(int64_t));
    TanView tan = {2, 0, dvz, ptr, NULL, NULL, NULL, NULL, 0};

    for (int it = 0; it < 60; it++) {
        memset(T, 0, sizeof(T));
        T[0] = 1.0;
        T[TANGENT_WIDTH + 1] = 1.0;
        double sx, sy;
        int64_t e, v;
        walk_general(sys, &tan, stop, 1, 0, x0, y0, z0, l, m, n, T, scratch, 0, NULL, NULL, &sx, &sy, &e, &v);
        double hx = sx - tx;
        double hy = sy - ty;
        if (!(isfinite(hx) && isfinite(hy))) break;
        if (fmax_nan(fabs(hx), fabs(hy)) < 1e-13) break;
        double jxx = T[0], jyx = T[1], jxy = T[TANGENT_WIDTH], jyy = T[TANGENT_WIDTH + 1];
        double det = jxx * jyy - jxy * jyx;
        if (fabs(det) < 1e-14) det = 1e-14;
        double dx = (-hx * jyy + hy * jxy) / det;
        double dy = (-hy * jxx + hx * jyx) / det;
        double step = fmax_nan(fabs(dx), fabs(dy));
        double s = (step > cap) ? (cap / step) : 1.0;
        x0 += s * dx;
        y0 += s * dy;
    }
    if (S > 256) { free(dvz); free(ptr); }
    *ox = x0;
    *oy = y0;
}

typedef struct {
    SysView sys;
    int stop;
    double cap;
    const double *x0, *y0, *z0, *d, *tx, *ty;
    double *ox, *oy;
} AimPosCtx;

static void aim_pos_chunk(void *vctx, size_t start, size_t end) {
    const AimPosCtx *c = (const AimPosCtx *)vctx;
    for (size_t i = start; i < end; i++) {
        aim_pos_one(&c->sys, c->stop, c->x0[i], c->y0[i], c->z0[i],
                    c->d[i * 3], c->d[i * 3 + 1], c->d[i * 3 + 2],
                    c->tx[i], c->ty[i], c->cap, &c->ox[i], &c->oy[i]);
    }
}

static inline void dir_hit(const SysView *sys, const TanView *tan, int stop,
                           double x0, double y0, double z0, double ux, double uy,
                           double *T, double *scratch, double *sx, double *sy) {
    double w = sqrt(ux * ux + uy * uy + 1.0);
    double inv_w = 1.0 / w;
    double inv_w3 = inv_w * inv_w * inv_w;
    memset(T, 0, 2 * TANGENT_WIDTH * sizeof(double));
    T[3] = inv_w - ux * ux * inv_w3;
    T[4] = -ux * uy * inv_w3;
    T[5] = -ux * inv_w3;
    T[TANGENT_WIDTH + 3] = -ux * uy * inv_w3;
    T[TANGENT_WIDTH + 4] = inv_w - uy * uy * inv_w3;
    T[TANGENT_WIDTH + 5] = -uy * inv_w3;
    int64_t e, v;
    walk_general(sys, tan, stop, 1, 0, x0, y0, z0, ux * inv_w, uy * inv_w, inv_w,
                 T, scratch, 0, NULL, NULL, sx, sy, &e, &v);
}

static inline int aim_dir_newton(const SysView *sys, const TanView *tan, int stop,
                                 double x0, double y0, double z0,
                                 double *pux, double *puy, double tx, double ty,
                                 double trust, double *T, double *scratch) {
    double ux = *pux, uy = *puy;
    double sx, sy;
    dir_hit(sys, tan, stop, x0, y0, z0, ux, uy, T, scratch, &sx, &sy);
    double fx = sx - tx, fy = sy - ty;
    double best = fmax_nan(fabs(fx), fabs(fy));
    double bx = ux, by = uy;
    for (int it = 0; it < 8; it++) {
        double norm = fmax_nan(fabs(fx), fabs(fy));
        if (norm < 1e-14) { *pux = ux; *puy = uy; return 1; }
        if (norm < best) { best = norm; bx = ux; by = uy; }
        double jxx = T[0], jyx = T[1], jxy = T[TANGENT_WIDTH], jyy = T[TANGENT_WIDTH + 1];
        double det = jxx * jyy - jxy * jyx;
        if (fabs(det) < 1e-18) { *pux = bx; *puy = by; return 0; }
        double px = -(jyy * fx - jxy * fy) / det;
        double py = -(jxx * fy - jyx * fx) / det;
        double step = fmax_nan(fmax_nan(fabs(px), fabs(py)), 1e-18);
        double lim = trust / step;
        if (lim > 1.0) lim = 1.0;
        int accepted = 0;
        double cx = ux, cy = uy, gx = fx, gy = fy;
        for (int ls = 0; ls < 8; ls++) {
            cx = ux + lim * px;
            cy = uy + lim * py;
            dir_hit(sys, tan, stop, x0, y0, z0, cx, cy, T, scratch, &sx, &sy);
            gx = sx - tx; gy = sy - ty;
            if (fmax_nan(fabs(gx), fabs(gy)) < norm) { accepted = 1; break; }
            lim *= 0.5;
        }
        if (!accepted) { *pux = bx; *puy = by; return 0; }
        ux = cx; uy = cy; fx = gx; fy = gy;
    }
    if (fmax_nan(fabs(fx), fabs(fy)) < 1e-10) { *pux = ux; *puy = uy; return 1; }
    *pux = bx; *puy = by;
    return 0;
}

static inline int aim_dir_one(const SysView *sys, int stop,
                              double x0, double y0, double z0,
                              double ux, double uy, double tx, double ty,
                              double *ox, double *oy) {
    double T[2 * TANGENT_WIDTH];
    double scratch[2 * 6];
    double dvz_zero[512];
    int64_t ptr_zero[257];
    int S = sys->S;
    double *dvz = (S <= 256) ? dvz_zero : (double *)calloc((size_t)S * 2, sizeof(double));
    if (S <= 256) memset(dvz_zero, 0, (size_t)S * 2 * sizeof(double));
    int64_t *ptr = (S <= 256) ? ptr_zero : (int64_t *)calloc((size_t)(S + 1), sizeof(int64_t));
    if (S <= 256) memset(ptr_zero, 0, (size_t)(S + 1) * sizeof(int64_t));
    TanView tan = {2, 0, dvz, ptr, NULL, NULL, NULL, NULL, 0};

    double s = 0.0, ds = 0.125;
    int converged = 1;
    while (s < 1.0 - 1e-12) {
        double step = (ds < 1.0 - s) ? ds : (1.0 - s);
        double nx = ux, ny = uy;
        if (aim_dir_newton(sys, &tan, stop, x0, y0, z0, &nx, &ny,
                           (s + step) * tx, (s + step) * ty, 0.02, T, scratch)) {
            ux = nx; uy = ny; s += step;
            ds = ds * 1.6;
            if (ds > 0.25) ds = 0.25;
            continue;
        }
        ds *= 0.5;
        if (ds < 1e-3) { converged = 0; break; }
    }
    if (S > 256) { free(dvz); free(ptr); }
    *ox = ux; *oy = uy;
    return converged;
}

typedef struct {
    SysView sys;
    int stop;
    const double *x0, *y0, *z0, *ux, *uy, *tx, *ty;
    double *ox, *oy;
    uint8_t *ok;
} AimDirCtx;

static void aim_dir_chunk(void *vctx, size_t start, size_t end) {
    const AimDirCtx *c = (const AimDirCtx *)vctx;
    for (size_t i = start; i < end; i++) {
        c->ok[i] = (uint8_t)aim_dir_one(&c->sys, c->stop, c->x0[i], c->y0[i], c->z0[i],
                                        c->ux[i], c->uy[i], c->tx[i], c->ty[i],
                                        &c->ox[i], &c->oy[i]);
    }
}

typedef struct {
    size_t n_rays;
    int pixels;
    double c0;
    double dc;
    double two_pi_over_lam;
    const double *dir_x;
    const double *dir_y;
    const double *w_re;
    const double *w_im;
    double *out_re;
    double *out_im;
} HuygensCtx;

static void huygens_row_chunk(void *vctx, size_t y_start, size_t y_end) {
    const HuygensCtx *c = (const HuygensCtx *)vctx;
    const int P = c->pixels;
    const size_t N = c->n_rays;
    const double c0 = c->c0;
    const double dc = c->dc;
    const double two_pi = 2.0 * M_PI;

    double stack_xr[512], stack_xi[512];
    double *xr = (P <= 512) ? stack_xr : (double *)malloc((size_t)P * sizeof(double));
    double *xi = (P <= 512) ? stack_xi : (double *)malloc((size_t)P * sizeof(double));

    for (size_t r = 0; r < N; r++) {
        double dx = c->dir_x[r];
        double dy = c->dir_y[r];
        double wr = c->w_re[r];
        double wi = c->w_im[r];

        double ax0 = -two_pi * dx * c0;
        double dax = -two_pi * dx * dc;
        double cur_xr = cos(ax0), cur_xi = sin(ax0);
        double step_xr = cos(dax), step_xi = sin(dax);
        for (int m = 0; m < P; m++) {
            xr[m] = cur_xr;
            xi[m] = cur_xi;
            double nr = cur_xr * step_xr - cur_xi * step_xi;
            double ni = cur_xr * step_xi + cur_xi * step_xr;
            cur_xr = nr;
            cur_xi = ni;
        }

        double ay0 = -two_pi * dy * (c0 + (double)y_start * dc);
        double day = -two_pi * dy * dc;
        double cur_yr = cos(ay0), cur_yi = sin(ay0);
        double step_yr = cos(day), step_yi = sin(day);
        for (size_t row = y_start; row < y_end; row++) {
            double ayr = cur_yr * wr - cur_yi * wi;
            double ayi = cur_yr * wi + cur_yi * wr;
            double *dst_r = c->out_re + row * (size_t)P;
            double *dst_i = c->out_im + row * (size_t)P;
            for (int m = 0; m < P; m++) {
                dst_r[m] += ayr * xr[m] - ayi * xi[m];
                dst_i[m] += ayr * xi[m] + ayi * xr[m];
            }
            double nr = cur_yr * step_yr - cur_yi * step_yi;
            double ni = cur_yr * step_yi + cur_yi * step_yr;
            cur_yr = nr;
            cur_yi = ni;
        }
    }

    if (P > 512) {
        free(xr);
        free(xi);
    }
}

static int parse_sys_view(PyObject *mode_o, PyObject *P_o, PyObject *AP_o, PyObject *vz_o,
                          PyObject *nafter_o, PyObject *mirror_o, PyObject *sign_o,
                          PyObject *index_o, double n0, double lam,
                          PyObject *poses_o, PyObject *dposes_o, SysView *sv) {
    PyArrayObject *mode_a = (PyArrayObject *)mode_o;
    PyArrayObject *P_a = (PyArrayObject *)P_o;
    PyArrayObject *AP_a = (PyArrayObject *)AP_o;
    PyArrayObject *vz_a = (PyArrayObject *)vz_o;
    PyArrayObject *nafter_a = (PyArrayObject *)nafter_o;
    PyArrayObject *mirror_a = (PyArrayObject *)mirror_o;
    PyArrayObject *sign_a = (PyArrayObject *)sign_o;
    PyArrayObject *index_a = (PyArrayObject *)index_o;

    sv->S = (int)PyArray_SIZE(mode_a);
    sv->last = sv->S - 1;
    sv->mode = (const int64_t *)PyArray_DATA(mode_a);
    sv->P = (const double *)PyArray_DATA(P_a);
    sv->AP = (const double *)PyArray_DATA(AP_a);
    sv->vz = (const double *)PyArray_DATA(vz_a);
    sv->nafter = (const double *)PyArray_DATA(nafter_a);
    sv->mirror = (const uint8_t *)PyArray_DATA(mirror_a);
    sv->sign = (const double *)PyArray_DATA(sign_a);
    sv->index = (const int64_t *)PyArray_DATA(index_a);
    sv->n0 = n0;
    sv->lam = lam;
    if (poses_o != Py_None) {
        sv->has_poses = 1;
        sv->poses = (const double *)PyArray_DATA((PyArrayObject *)poses_o);
    } else {
        sv->has_poses = 0;
        sv->poses = NULL;
    }
    if (dposes_o != Py_None && PyArray_SIZE((PyArrayObject *)dposes_o) > 0) {
        sv->has_dposes = 1;
        sv->dposes = (const double *)PyArray_DATA((PyArrayObject *)dposes_o);
    } else {
        sv->has_dposes = 0;
        sv->dposes = NULL;
    }
    return 1;
}

static PyObject *py_trace(PyObject *self, PyObject *args) {
    PyObject *mode_o, *P_o, *AP_o, *vz_o, *nafter_o, *mirror_o, *sign_o, *index_o;
    double n0, lam;
    PyObject *poses_o, *dposes_o;
    int last, out_mode;
    PyObject *x0_o, *y0_o, *z0_o, *d_o;
    PyObject *seed_o, *dvz_o, *ptr_o, *lvar_o, *lcol_o, *lmult_o, *slot_o;
    int n_slots;

    if (!PyArg_ParseTuple(args, "OOOOOOOOddOOiiOOOOOOOOOOOi",
                          &mode_o, &P_o, &AP_o, &vz_o, &nafter_o, &mirror_o, &sign_o, &index_o,
                          &n0, &lam, &poses_o, &dposes_o, &last, &out_mode,
                          &x0_o, &y0_o, &z0_o, &d_o,
                          &seed_o, &dvz_o, &ptr_o, &lvar_o, &lcol_o, &lmult_o, &slot_o, &n_slots)) {
        return NULL;
    }

    TraceCtx ctx;
    parse_sys_view(mode_o, P_o, AP_o, vz_o, nafter_o, mirror_o, sign_o, index_o,
                   n0, lam, poses_o, dposes_o, &ctx.sys);
    ctx.last = last;
    ctx.out_mode = out_mode;

    PyArrayObject *x0_a = (PyArrayObject *)x0_o;
    PyArrayObject *y0_a = (PyArrayObject *)y0_o;
    PyArrayObject *z0_a = (PyArrayObject *)z0_o;
    PyArrayObject *d_a = (PyArrayObject *)d_o;
    npy_intp n_ray = PyArray_SIZE(x0_a);
    int S = ctx.sys.S;

    ctx.x0 = (const double *)PyArray_DATA(x0_a);
    ctx.y0 = (const double *)PyArray_DATA(y0_a);
    ctx.z0 = (const double *)PyArray_DATA(z0_a);
    ctx.d = (const double *)PyArray_DATA(d_a);

    int P_vars = 0;
    if (seed_o != Py_None) {
        PyArrayObject *seed_a = (PyArrayObject *)seed_o;
        P_vars = (int)PyArray_DIM(seed_a, 1);
        ctx.seed = (const double *)PyArray_DATA(seed_a);
        ctx.tan.P_vars = P_vars;
        ctx.tan.dvz = (const double *)PyArray_DATA((PyArrayObject *)dvz_o);
        ctx.tan.ptr = (const int64_t *)PyArray_DATA((PyArrayObject *)ptr_o);
        ctx.tan.lvar = (const int64_t *)PyArray_DATA((PyArrayObject *)lvar_o);
        ctx.tan.lcol = (const int64_t *)PyArray_DATA((PyArrayObject *)lcol_o);
        ctx.tan.lmult = (const double *)PyArray_DATA((PyArrayObject *)lmult_o);
        ctx.tan.slot = (const int64_t *)PyArray_DATA((PyArrayObject *)slot_o);
        ctx.tan.has_links = PyArray_SIZE((PyArrayObject *)lvar_o) > 0;
        ctx.tan.n_slots = n_slots;
    } else {
        memset(&ctx.tan, 0, sizeof(ctx.tan));
        ctx.seed = NULL;
    }

    PyArrayObject *out_a;
    if (out_mode == 1) {
        npy_intp dims[3] = {n_ray, S, 7};
        out_a = (PyArrayObject *)PyArray_EMPTY(3, dims, NPY_FLOAT64, 0);
    } else if (out_mode == 2) {
        npy_intp dims[2] = {n_ray, 7};
        out_a = (PyArrayObject *)PyArray_EMPTY(2, dims, NPY_FLOAT64, 0);
    } else {
        npy_intp dims[3] = {n_ray, 2, 7};
        out_a = (PyArrayObject *)PyArray_EMPTY(3, dims, NPY_FLOAT64, 0);
    }
    npy_intp rdim[1] = {n_ray};
    PyArrayObject *err_a = (PyArrayObject *)PyArray_EMPTY(1, rdim, NPY_INT64, 0);
    PyArrayObject *vig_a = (PyArrayObject *)PyArray_EMPTY(1, rdim, NPY_INT64, 0);
    PyArrayObject *out_t_a = NULL;
    if (P_vars > 0) {
        npy_intp tdims[4] = {n_ray, n_slots, P_vars, 7};
        out_t_a = (PyArrayObject *)PyArray_EMPTY(4, tdims, NPY_FLOAT64, 0);
    }

    if (!out_a || !err_a || !vig_a || (P_vars > 0 && !out_t_a)) {
        Py_XDECREF(out_a); Py_XDECREF(err_a); Py_XDECREF(vig_a); Py_XDECREF(out_t_a);
        return PyErr_NoMemory();
    }

    ctx.out = (double *)PyArray_DATA(out_a);
    ctx.out_t = out_t_a ? (double *)PyArray_DATA(out_t_a) : NULL;
    ctx.err = (int64_t *)PyArray_DATA(err_a);
    ctx.vig = (int64_t *)PyArray_DATA(vig_a);

    size_t min_chunk = (P_vars > 0) ? (size_t)(256 / (P_vars > 1 ? P_vars : 1)) : 256;
    if (min_chunk < 16) min_chunk = 16;

    Py_BEGIN_ALLOW_THREADS
    parallel_for((size_t)n_ray, min_chunk, trace_chunk, &ctx);
    Py_END_ALLOW_THREADS

    PyObject *ret = PyTuple_New(4);
    PyTuple_SET_ITEM(ret, 0, (PyObject *)out_a);
    PyTuple_SET_ITEM(ret, 1, (PyObject *)err_a);
    PyTuple_SET_ITEM(ret, 2, (PyObject *)vig_a);
    if (out_t_a) {
        PyTuple_SET_ITEM(ret, 3, (PyObject *)out_t_a);
    } else {
        Py_INCREF(Py_None);
        PyTuple_SET_ITEM(ret, 3, Py_None);
    }
    return ret;
}

static PyObject *py_aim_positions(PyObject *self, PyObject *args) {
    PyObject *mode_o, *P_o, *AP_o, *vz_o, *nafter_o, *mirror_o, *sign_o, *index_o;
    double n0, lam, cap;
    PyObject *poses_o;
    int stop;
    PyObject *x0_o, *y0_o, *z0_o, *d_o, *tx_o, *ty_o;

    if (!PyArg_ParseTuple(args, "OOOOOOOOddOiOOOOOOd",
                          &mode_o, &P_o, &AP_o, &vz_o, &nafter_o, &mirror_o, &sign_o, &index_o,
                          &n0, &lam, &poses_o, &stop,
                          &x0_o, &y0_o, &z0_o, &d_o, &tx_o, &ty_o, &cap)) {
        return NULL;
    }

    AimPosCtx ctx;
    parse_sys_view(mode_o, P_o, AP_o, vz_o, nafter_o, mirror_o, sign_o, index_o,
                   n0, lam, poses_o, Py_None, &ctx.sys);
    ctx.stop = stop;
    ctx.cap = cap;
    npy_intp n_ray = PyArray_SIZE((PyArrayObject *)x0_o);
    ctx.x0 = (const double *)PyArray_DATA((PyArrayObject *)x0_o);
    ctx.y0 = (const double *)PyArray_DATA((PyArrayObject *)y0_o);
    ctx.z0 = (const double *)PyArray_DATA((PyArrayObject *)z0_o);
    ctx.d = (const double *)PyArray_DATA((PyArrayObject *)d_o);
    ctx.tx = (const double *)PyArray_DATA((PyArrayObject *)tx_o);
    ctx.ty = (const double *)PyArray_DATA((PyArrayObject *)ty_o);

    npy_intp dims[1] = {n_ray};
    PyArrayObject *ox_a = (PyArrayObject *)PyArray_EMPTY(1, dims, NPY_FLOAT64, 0);
    PyArrayObject *oy_a = (PyArrayObject *)PyArray_EMPTY(1, dims, NPY_FLOAT64, 0);
    if (!ox_a || !oy_a) { Py_XDECREF(ox_a); Py_XDECREF(oy_a); return PyErr_NoMemory(); }
    ctx.ox = (double *)PyArray_DATA(ox_a);
    ctx.oy = (double *)PyArray_DATA(oy_a);

    Py_BEGIN_ALLOW_THREADS
    parallel_for((size_t)n_ray, 128, aim_pos_chunk, &ctx);
    Py_END_ALLOW_THREADS

    return Py_BuildValue("(NN)", ox_a, oy_a);
}

static PyObject *py_aim_directions(PyObject *self, PyObject *args) {
    PyObject *mode_o, *P_o, *AP_o, *vz_o, *nafter_o, *mirror_o, *sign_o, *index_o;
    double n0, lam;
    PyObject *poses_o;
    int stop;
    PyObject *x0_o, *y0_o, *z0_o, *ux_o, *uy_o, *tx_o, *ty_o;

    if (!PyArg_ParseTuple(args, "OOOOOOOOddOiOOOOOOO",
                          &mode_o, &P_o, &AP_o, &vz_o, &nafter_o, &mirror_o, &sign_o, &index_o,
                          &n0, &lam, &poses_o, &stop,
                          &x0_o, &y0_o, &z0_o, &ux_o, &uy_o, &tx_o, &ty_o)) {
        return NULL;
    }

    AimDirCtx ctx;
    parse_sys_view(mode_o, P_o, AP_o, vz_o, nafter_o, mirror_o, sign_o, index_o,
                   n0, lam, poses_o, Py_None, &ctx.sys);
    ctx.stop = stop;
    npy_intp n_ray = PyArray_SIZE((PyArrayObject *)x0_o);
    ctx.x0 = (const double *)PyArray_DATA((PyArrayObject *)x0_o);
    ctx.y0 = (const double *)PyArray_DATA((PyArrayObject *)y0_o);
    ctx.z0 = (const double *)PyArray_DATA((PyArrayObject *)z0_o);
    ctx.ux = (const double *)PyArray_DATA((PyArrayObject *)ux_o);
    ctx.uy = (const double *)PyArray_DATA((PyArrayObject *)uy_o);
    ctx.tx = (const double *)PyArray_DATA((PyArrayObject *)tx_o);
    ctx.ty = (const double *)PyArray_DATA((PyArrayObject *)ty_o);

    npy_intp dims[1] = {n_ray};
    PyArrayObject *ox_a = (PyArrayObject *)PyArray_EMPTY(1, dims, NPY_FLOAT64, 0);
    PyArrayObject *oy_a = (PyArrayObject *)PyArray_EMPTY(1, dims, NPY_FLOAT64, 0);
    PyArrayObject *ok_a = (PyArrayObject *)PyArray_EMPTY(1, dims, NPY_BOOL, 0);
    if (!ox_a || !oy_a || !ok_a) {
        Py_XDECREF(ox_a); Py_XDECREF(oy_a); Py_XDECREF(ok_a);
        return PyErr_NoMemory();
    }
    ctx.ox = (double *)PyArray_DATA(ox_a);
    ctx.oy = (double *)PyArray_DATA(oy_a);
    ctx.ok = (uint8_t *)PyArray_DATA(ok_a);

    Py_BEGIN_ALLOW_THREADS
    parallel_for((size_t)n_ray, 32, aim_dir_chunk, &ctx);
    Py_END_ALLOW_THREADS

    return Py_BuildValue("(NNN)", ox_a, oy_a, ok_a);
}

static PyObject *py_stop_hits(PyObject *self, PyObject *args) {
    PyObject *mode_o, *P_o, *AP_o, *vz_o, *nafter_o, *mirror_o, *sign_o, *index_o;
    double n0, lam;
    PyObject *poses_o;
    int stop;
    PyObject *x0_o, *y0_o, *z0_o, *d_o;

    if (!PyArg_ParseTuple(args, "OOOOOOOOddOiOOOO",
                          &mode_o, &P_o, &AP_o, &vz_o, &nafter_o, &mirror_o, &sign_o, &index_o,
                          &n0, &lam, &poses_o, &stop,
                          &x0_o, &y0_o, &z0_o, &d_o)) {
        return NULL;
    }

    SysView sv;
    parse_sys_view(mode_o, P_o, AP_o, vz_o, nafter_o, mirror_o, sign_o, index_o,
                   n0, lam, poses_o, Py_None, &sv);
    npy_intp n_ray = PyArray_SIZE((PyArrayObject *)x0_o);
    const double *x0 = (const double *)PyArray_DATA((PyArrayObject *)x0_o);
    const double *y0 = (const double *)PyArray_DATA((PyArrayObject *)y0_o);
    const double *z0 = (const double *)PyArray_DATA((PyArrayObject *)z0_o);
    const double *d = (const double *)PyArray_DATA((PyArrayObject *)d_o);

    npy_intp dims[1] = {n_ray};
    PyArrayObject *ox_a = (PyArrayObject *)PyArray_EMPTY(1, dims, NPY_FLOAT64, 0);
    PyArrayObject *oy_a = (PyArrayObject *)PyArray_EMPTY(1, dims, NPY_FLOAT64, 0);
    if (!ox_a || !oy_a) { Py_XDECREF(ox_a); Py_XDECREF(oy_a); return PyErr_NoMemory(); }
    double *ox = (double *)PyArray_DATA(ox_a);
    double *oy = (double *)PyArray_DATA(oy_a);

    Py_BEGIN_ALLOW_THREADS
    for (npy_intp i = 0; i < n_ray; i++) {
        int64_t e, v;
        if (!sv.has_poses) {
            walk_plain_coaxial(&sv, stop, 1, 0, x0[i], y0[i], z0[i],
                               d[i * 3], d[i * 3 + 1], d[i * 3 + 2],
                               0, NULL, &ox[i], &oy[i], &e, &v);
        } else {
            walk_general(&sv, NULL, stop, 1, 0, x0[i], y0[i], z0[i],
                         d[i * 3], d[i * 3 + 1], d[i * 3 + 2],
                         NULL, NULL, 0, NULL, NULL, &ox[i], &oy[i], &e, &v);
        }
    }
    Py_END_ALLOW_THREADS

    return Py_BuildValue("(NN)", ox_a, oy_a);
}

static PyObject *py_sag(PyObject *self, PyObject *args) {
    PyObject *row_o, *x_o, *y_o;
    if (!PyArg_ParseTuple(args, "OOO", &row_o, &x_o, &y_o)) return NULL;
    const double *row = (const double *)PyArray_DATA((PyArrayObject *)row_o);
    const double *x = (const double *)PyArray_DATA((PyArrayObject *)x_o);
    const double *y = (const double *)PyArray_DATA((PyArrayObject *)y_o);
    npy_intp n = PyArray_SIZE((PyArrayObject *)x_o);
    npy_intp dims[1] = {n};
    PyArrayObject *z_a = (PyArrayObject *)PyArray_EMPTY(1, dims, NPY_FLOAT64, 0);
    PyArrayObject *zx_a = (PyArrayObject *)PyArray_EMPTY(1, dims, NPY_FLOAT64, 0);
    PyArrayObject *zy_a = (PyArrayObject *)PyArray_EMPTY(1, dims, NPY_FLOAT64, 0);
    if (!z_a || !zx_a || !zy_a) { Py_XDECREF(z_a); Py_XDECREF(zx_a); Py_XDECREF(zy_a); return PyErr_NoMemory(); }
    double *z = (double *)PyArray_DATA(z_a);
    double *zx = (double *)PyArray_DATA(zx_a);
    double *zy = (double *)PyArray_DATA(zy_a);
    Py_BEGIN_ALLOW_THREADS
    for (npy_intp i = 0; i < n; i++) {
        sag_eval(row, x[i], y[i], &z[i], &zx[i], &zy[i]);
    }
    Py_END_ALLOW_THREADS
    return Py_BuildValue("(NNN)", z_a, zx_a, zy_a);
}

static PyObject *py_clipped(PyObject *self, PyObject *args) {
    PyObject *ap_o, *x_o, *y_o;
    if (!PyArg_ParseTuple(args, "OOO", &ap_o, &x_o, &y_o)) return NULL;
    const double *ap = (const double *)PyArray_DATA((PyArrayObject *)ap_o);
    const double *x = (const double *)PyArray_DATA((PyArrayObject *)x_o);
    const double *y = (const double *)PyArray_DATA((PyArrayObject *)y_o);
    npy_intp n = PyArray_SIZE((PyArrayObject *)x_o);
    npy_intp dims[1] = {n};
    PyArrayObject *out_a = (PyArrayObject *)PyArray_EMPTY(1, dims, NPY_BOOL, 0);
    if (!out_a) return PyErr_NoMemory();
    uint8_t *out = (uint8_t *)PyArray_DATA(out_a);
    Py_BEGIN_ALLOW_THREADS
    for (npy_intp i = 0; i < n; i++) {
        out[i] = (uint8_t)clipped_eval(ap, x[i], y[i]);
    }
    Py_END_ALLOW_THREADS
    return (PyObject *)out_a;
}

typedef struct {
    size_t n_rays;
    int pixels;
    double c0;
    double dc;
    const double *dir_x;
    const double *dir_y;
    const double *w_re;
    const double *w_im;
    double *X_out;
    double *Y_out;
} HuygensPhasorCtx;

static void huygens_phasors_chunk(void *vctx, size_t r_start, size_t r_end) {
    const HuygensPhasorCtx *c = (const HuygensPhasorCtx *)vctx;
    const int P = c->pixels;
    const size_t N = c->n_rays;
    const double c0 = c->c0;
    const double dc = c->dc;
    const double two_pi = 2.0 * M_PI;

    for (size_t r = r_start; r < r_end; r++) {
        double dx = c->dir_x[r];
        double dy = c->dir_y[r];
        double wr = c->w_re[r];
        double wi = c->w_im[r];

        double ax0 = -two_pi * dx * c0;
        double dax = -two_pi * dx * dc;
        double cur_xr = cos(ax0), cur_xi = sin(ax0);
        double step_xr = cos(dax), step_xi = sin(dax);
        double *xrow = c->X_out + r * (size_t)P * 2;
        for (int m = 0; m < P; m++) {
            xrow[m * 2] = cur_xr;
            xrow[m * 2 + 1] = cur_xi;
            double nr = cur_xr * step_xr - cur_xi * step_xi;
            double ni = cur_xr * step_xi + cur_xi * step_xr;
            cur_xr = nr;
            cur_xi = ni;
        }

        double ay0 = -two_pi * dy * c0;
        double day = -two_pi * dy * dc;
        double y0r = cos(ay0), y0i = sin(ay0);
        double cur_yr = y0r * wr - y0i * wi;
        double cur_yi = y0r * wi + y0i * wr;
        double step_yr = cos(day), step_yi = sin(day);
        for (int row = 0; row < P; row++) {
            double *ydst = c->Y_out + ((size_t)row * N + r) * 2;
            ydst[0] = cur_yr;
            ydst[1] = cur_yi;
            double nr = cur_yr * step_yr - cur_yi * step_yi;
            double ni = cur_yr * step_yi + cur_yi * step_yr;
            cur_yr = nr;
            cur_yi = ni;
        }
    }
}

static PyObject *py_huygens_phasors(PyObject *self, PyObject *args) {
    PyObject *dx_o, *dy_o, *wr_o, *wi_o;
    int pixels;
    double c0, dc;
    if (!PyArg_ParseTuple(args, "OOOOidd", &dx_o, &dy_o, &wr_o, &wi_o, &pixels, &c0, &dc)) {
        return NULL;
    }
    npy_intp n_rays = PyArray_SIZE((PyArrayObject *)dx_o);
    npy_intp xdims[2] = {n_rays, pixels};
    npy_intp ydims[2] = {pixels, n_rays};
    PyArrayObject *X_a = (PyArrayObject *)PyArray_EMPTY(2, xdims, NPY_COMPLEX128, 0);
    PyArrayObject *Y_a = (PyArrayObject *)PyArray_EMPTY(2, ydims, NPY_COMPLEX128, 0);
    if (!X_a || !Y_a) { Py_XDECREF(X_a); Py_XDECREF(Y_a); return PyErr_NoMemory(); }

    HuygensPhasorCtx ctx = {
        (size_t)n_rays, pixels, c0, dc,
        (const double *)PyArray_DATA((PyArrayObject *)dx_o),
        (const double *)PyArray_DATA((PyArrayObject *)dy_o),
        (const double *)PyArray_DATA((PyArrayObject *)wr_o),
        (const double *)PyArray_DATA((PyArrayObject *)wi_o),
        (double *)PyArray_DATA(X_a),
        (double *)PyArray_DATA(Y_a)
    };

    Py_BEGIN_ALLOW_THREADS
    parallel_for((size_t)n_rays, 64, huygens_phasors_chunk, &ctx);
    Py_END_ALLOW_THREADS

    return Py_BuildValue("(NN)", Y_a, X_a);
}

static PyObject *py_huygens_accumulate(PyObject *self, PyObject *args) {
    PyObject *dx_o, *dy_o, *wr_o, *wi_o;
    int pixels;
    double c0, dc;
    if (!PyArg_ParseTuple(args, "OOOOidd", &dx_o, &dy_o, &wr_o, &wi_o, &pixels, &c0, &dc)) {
        return NULL;
    }
    npy_intp n_rays = PyArray_SIZE((PyArrayObject *)dx_o);
    npy_intp dims[2] = {pixels, pixels};
    PyArrayObject *re_a = (PyArrayObject *)PyArray_ZEROS(2, dims, NPY_FLOAT64, 0);
    PyArrayObject *im_a = (PyArrayObject *)PyArray_ZEROS(2, dims, NPY_FLOAT64, 0);
    if (!re_a || !im_a) { Py_XDECREF(re_a); Py_XDECREF(im_a); return PyErr_NoMemory(); }

    HuygensCtx ctx = {
        (size_t)n_rays, pixels, c0, dc, 0.0,
        (const double *)PyArray_DATA((PyArrayObject *)dx_o),
        (const double *)PyArray_DATA((PyArrayObject *)dy_o),
        (const double *)PyArray_DATA((PyArrayObject *)wr_o),
        (const double *)PyArray_DATA((PyArrayObject *)wi_o),
        (double *)PyArray_DATA(re_a),
        (double *)PyArray_DATA(im_a)
    };

    Py_BEGIN_ALLOW_THREADS
    parallel_for((size_t)pixels, 8, huygens_row_chunk, &ctx);
    Py_END_ALLOW_THREADS

    return Py_BuildValue("(NN)", re_a, im_a);
}

#include "_fast_opt.inc"
#include "_fast_mc.inc"

static PyMethodDef NativeMethods[] = {
    {"trace", py_trace, METH_VARARGS, ""},
    {"aim_positions", py_aim_positions, METH_VARARGS, ""},
    {"aim_directions", py_aim_directions, METH_VARARGS, ""},
    {"stop_hits", py_stop_hits, METH_VARARGS, ""},
    {"sag", py_sag, METH_VARARGS, ""},
    {"clipped", py_clipped, METH_VARARGS, ""},
    {"huygens_accumulate", py_huygens_accumulate, METH_VARARGS, ""},
    {"huygens_phasors", py_huygens_phasors, METH_VARARGS, ""},
    {"fast_opt_create", py_fast_opt_create, METH_VARARGS, ""},
    {"fast_opt_measure", py_fast_opt_measure, METH_VARARGS, ""},
    {"fast_opt_jacobian", py_fast_opt_jacobian, METH_VARARGS, ""},
    {"mc_batch", py_mc_batch, METH_VARARGS, ""},
    {NULL, NULL, 0, NULL}
};

static struct PyModuleDef nativemodule = {
    PyModuleDef_HEAD_INIT,
    "_native",
    NULL,
    -1,
    NativeMethods
};

PyMODINIT_FUNC PyInit__native(void) {
    import_array();
    return PyModule_Create(&nativemodule);
}
