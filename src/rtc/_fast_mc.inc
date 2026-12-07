enum {
    MC_TRAD = 0,
    MC_TCUR = 1,
    MC_TCON = 2,
    MC_TTHI = 3,
    MC_TIND = 4,
    MC_TABB = 5,
    MC_TPAR = 6,
    MC_TSDI = 7
};

enum {
    MC_CRIT_WAVEFRONT = 0,
    MC_CRIT_SPOT = 1,
    MC_CRIT_SPOT_X = 2,
    MC_CRIT_SPOT_Y = 3
};

typedef struct {
    int runs;
    int n_tols;
    int S, W, F;
    int primary_wave;
    int stop_idx;
    int ap_type;
    double ap_value;
    int crit_kind;
    int comp_paraxial;
    double nominal_focus_err;
    double field_max;

    const double *wave_um;
    const double *wave_mm;
    const double *wave_weight;
    const double *n0;

    const int64_t *mode;
    const double *base_P;
    const double *base_AP;
    const double *base_thick;
    const double *base_semi;
    const uint8_t *mirror;
    const double *sign;
    const int64_t *index;
    const double *base_nafter;
    const uint8_t *is_model;
    const double *base_nd;
    const double *base_vd;
    const double *base_dpgf;

    const int64_t *tol_spec;
    const double *deviations;

    const double *field_fw;
    const double *field_dir;
    int n_pupil;
    const double *pup_x;
    const double *pup_y;
    const double *pup_w;

    double *out_values;
    double *out_comp;
} McBatchCtx;

static inline double mc_focus_error(int S, const double *P, const double *thick,
                                    const double *na, double n0, int stop_idx,
                                    int ap_type, double ap_value, const double *semi) {
    double hy1[256], ub1[256], ua1[256];
    double hy2[256], ub2[256], ua2[256];
    paraxial_trace_val(S, P, thick, na, n0, 1.0, 0.0, hy1, ub1, ua1);
    paraxial_trace_val(S, P, thick, na, n0, 0.0, 1.0, hy2, ub2, ua2);
    double r;
    if (ap_type == AP_EPD) {
        r = 0.5 * ap_value;
    } else if (ap_type == AP_FNO) {
        double u_img = ua1[S - 2];
        r = 1.0 / (2.0 * ap_value * fabs(na[S - 2]) * fabs(u_img));
    } else {
        r = semi[stop_idx] / fabs(hy1[stop_idx]);
    }
    double h = r * hy1[S - 1];
    double u = r * ua1[S - 2];
    if (fabs(u) < 1e-15) return NAN;
    return -h / u;
}

static void mc_batch_chunk(void *vctx, size_t start, size_t end) {
    const McBatchCtx *c = (const McBatchCtx *)vctx;
    const int S = c->S, W = c->W, F = c->F, NP = c->n_pupil;

    double *P = (double *)malloc((size_t)S * ROW_WIDTH * sizeof(double));
    double *AP = (double *)malloc((size_t)S * 7 * sizeof(double));
    double *thick = (double *)malloc((size_t)S * sizeof(double));
    double *vz = (double *)malloc((size_t)S * sizeof(double));
    double *semi = (double *)malloc((size_t)S * sizeof(double));
    double *nafter = (double *)malloc((size_t)W * S * sizeof(double));
    double *nd = (double *)malloc((size_t)S * sizeof(double));
    double *vd = (double *)malloc((size_t)S * sizeof(double));

    double *opd_arr = (double *)malloc((size_t)(W * NP) * sizeof(double));
    double *l_arr = (double *)malloc((size_t)(W * NP) * sizeof(double));
    double *m_arr = (double *)malloc((size_t)(W * NP) * sizeof(double));
    double *wt_arr = (double *)malloc((size_t)(W * NP) * sizeof(double));
    int *wv_arr = (int *)malloc((size_t)(W * NP) * sizeof(int));

    for (size_t tr = start; tr < end; tr++) {
        memcpy(P, c->base_P, (size_t)S * ROW_WIDTH * sizeof(double));
        memcpy(AP, c->base_AP, (size_t)S * 7 * sizeof(double));
        memcpy(thick, c->base_thick, (size_t)S * sizeof(double));
        memcpy(semi, c->base_semi, (size_t)S * sizeof(double));
        memcpy(nafter, c->base_nafter, (size_t)W * S * sizeof(double));
        memcpy(nd, c->base_nd, (size_t)S * sizeof(double));
        memcpy(vd, c->base_vd, (size_t)S * sizeof(double));

        const double *dev = c->deviations + tr * (size_t)c->n_tols;
        int failed = 0;
        int glass_dirty = 0;

        for (int ti = 0; ti < c->n_tols; ti++) {
            int op = (int)c->tol_spec[ti * 4 + 0];
            int s1 = (int)c->tol_spec[ti * 4 + 1];
            int s2 = (int)c->tol_spec[ti * 4 + 2];
            int par = (int)c->tol_spec[ti * 4 + 3];
            double val = dev[ti];
            double *row = P + (size_t)s1 * ROW_WIDTH;
            if (op == MC_TRAD) {
                double cv = row[COL_CY];
                if (cv == 0.0) { failed = 1; break; }
                double rad = 1.0 / cv;
                if (par == 1) val *= rad / 100.0;
                if (rad + val == 0.0) { failed = 1; break; }
                double ncv = 1.0 / (rad + val);
                row[COL_CX] = ncv; row[COL_CY] = ncv;
            } else if (op == MC_TCUR) {
                row[COL_CX] += val; row[COL_CY] += val;
            } else if (op == MC_TCON) {
                row[COL_KX] += val; row[COL_KY] += val;
            } else if (op == MC_TTHI) {
                thick[s1] += val;
                if (s2 >= 0 && s2 != s1) thick[s2] -= val;
            } else if (op == MC_TIND) {
                nd[s1] += val; glass_dirty = 1;
            } else if (op == MC_TABB) {
                vd[s1] += val; glass_dirty = 1;
            } else if (op == MC_TPAR) {
                row[COL_EVEN + par - 1] += val;
                row[COL_HAS_EVEN] = 1.0;
            } else if (op == MC_TSDI) {
                semi[s1] += val;
            }
        }
        if (failed) { c->out_values[tr] = NAN; continue; }

        if (glass_dirty) {
            for (int k = 0; k < S; k++) {
                if (!c->is_model[k]) continue;
                for (int w = 0; w < W; w++) {
                    double nv = model_disp(c->wave_um[w], nd[k], vd[k], c->base_dpgf[k]);
                    if (!isfinite(nv) || nv <= 0.0) { failed = 1; break; }
                    nafter[(size_t)w * S + k] = c->sign[k] * nv;
                }
                if (failed) break;
            }
        }
        if (failed) { c->out_values[tr] = NAN; continue; }

        if (c->comp_paraxial) {
            double fe = mc_focus_error(S, P, thick, nafter + (size_t)c->primary_wave * S,
                                       c->n0[c->primary_wave], c->stop_idx, c->ap_type, c->ap_value, semi);
            if (!isfinite(fe)) { c->out_values[tr] = NAN; continue; }
            double delta = fe - c->nominal_focus_err;
            thick[S - 2] += delta;
            if (c->out_comp) c->out_comp[tr] = delta;
        }

        double z = 0.0;
        for (int k = 0; k < S; k++) { vz[k] = z; if (isfinite(thick[k])) z += thick[k]; }

        double z_ep_p, r_ep_p, z_xp_p = NAN;
        {
            int pw = c->primary_wave;
            const double *na = nafter + (size_t)pw * S;
            double hy1[256], ub1[256], ua1[256], hy2[256], ub2[256], ua2[256];
            paraxial_trace_val(S, P, thick, na, c->n0[pw], 1.0, 0.0, hy1, ub1, ua1);
            paraxial_trace_val(S, P, thick, na, c->n0[pw], 0.0, 1.0, hy2, ub2, ua2);
            double A = hy1[c->stop_idx], B = hy2[c->stop_idx];
            z_ep_p = (fabs(A) > 1e-15) ? (B / A) : INFINITY;
            if (c->ap_type == AP_EPD) r_ep_p = 0.5 * c->ap_value;
            else if (c->ap_type == AP_FNO) r_ep_p = 1.0 / (2.0 * c->ap_value * fabs(na[S - 2]) * fabs(ua1[S - 2]));
            else r_ep_p = semi[c->stop_idx] / fabs(A);

            if (c->crit_kind == MC_CRIT_WAVEFRONT) {
                SysView svp = {S, S - 1, 0, 0, c->mode, P, AP, vz, na,
                               c->mirror, c->sign, c->index, NULL, NULL, c->n0[pw], c->wave_mm[pw]};
                double height = 0.01;
                double ep[7], ox, oy;
                int64_t err = 0, vig = 0;
                double z0p = isfinite(z_ep_p) ? z_ep_p : 0.0;
                for (int attempt = 0; attempt < 10; attempt++) {
                    double sl = tan(height * (M_PI / 180.0));
                    double inv = 1.0 / sqrt(sl * sl + 1.0);
                    walk_plain_coaxial(&svp, S - 1, 0, 1, 0.0, 0.0, z0p, 0.0, sl * inv, inv, 2, ep, &ox, &oy, &err, &vig);
                    double cosine = 1.0 - 2.0 * (ep[3] * ep[3] + ep[4] * ep[4]);
                    if (err == 0 && cosine >= 0.9999) break;
                    height *= 0.1;
                }
                if (c->field_max > 0.0 && c->field_max < height) {
                    height = c->field_max;
                    double sl = tan(height * (M_PI / 180.0));
                    double inv = 1.0 / sqrt(sl * sl + 1.0);
                    walk_plain_coaxial(&svp, S - 1, 0, 1, 0.0, 0.0, z0p, 0.0, sl * inv, inv, 2, ep, &ox, &oy, &err, &vig);
                }
                if (err == 0 && ep[4] != 0.0) {
                    z_xp_p = ep[2] - ep[1] * ep[5] / ep[4];
                }
            }
        }
        if (c->crit_kind == MC_CRIT_WAVEFRONT && !isfinite(z_xp_p)) { c->out_values[tr] = NAN; continue; }
        double z0_p = isfinite(z_ep_p) ? z_ep_p : 0.0;

        double sg_img = c->sign[S - 1];
        double total_rss_sq = 0.0;

        for (int f = 0; f < F; f++) {
            double fw = c->field_fw[f];
            if (fw <= 0.0) continue;
            double d0x = c->field_dir[f * 3], d0y = c->field_dir[f * 3 + 1], d0z = c->field_dir[f * 3 + 2];

            if (c->crit_kind == MC_CRIT_WAVEFRONT) {

                int pw = c->primary_wave;
                SysView svp = {S, S - 1, 0, 0, c->mode, P, AP, vz, nafter + (size_t)pw * S,
                               c->mirror, c->sign, c->index, NULL, NULL, c->n0[pw], c->wave_mm[pw]};
                double ch_ep[14], ox, oy;
                int64_t ch_err, ch_vig;
                walk_plain_coaxial(&svp, S - 1, 0, 1, 0.0, 0.0, z0_p, d0x, d0y, d0z, 3, ch_ep, &ox, &oy, &ch_err, &ch_vig);
                if (ch_err != 0) { failed = 1; break; }
                double Cx = ch_ep[7], Cy = ch_ep[8], Cz = ch_ep[9];
                double chief_n = sg_img * ch_ep[12];
                if (fabs(chief_n) < 1e-14) { failed = 1; break; }
                double R = fabs(z_xp_p / chief_n);
                double rsign = (z_xp_p * chief_n > 0.0) ? 1.0 : -1.0;

                int n_ok = 0;
                double sum_w = 0.0;
                double wp_sum[32], wp_w[32];
                for (int w = 0; w < W; w++) { wp_sum[w] = 0.0; wp_w[w] = 0.0; }
                double cl = 0.0, cm = 0.0;

                for (int w = 0; w < W; w++) {
                    double ww = c->wave_weight[w];
                    if (ww <= 0.0) continue;
                    double n0_abs = fabs(c->n0[w]);
                    double n_img = fabs(nafter[(size_t)w * S + S - 1]);
                    double inv_lam = 1.0 / c->wave_mm[w];
                    SysView sv = {S, S - 1, 0, 0, c->mode, P, AP, vz, nafter + (size_t)w * S,
                                  c->mirror, c->sign, c->index, NULL, NULL, c->n0[w], c->wave_mm[w]};

                    double wch[14];
                    int64_t werr, wvig;
                    walk_plain_coaxial(&sv, S - 1, 0, 1, 0.0, 0.0, z0_p, d0x, d0y, d0z, 3, wch, &ox, &oy, &werr, &wvig);
                    if (werr != 0) continue;
                    double ch_inc = n0_abs * (wch[0] * d0x + wch[1] * d0y + (wch[2] + vz[0]) * d0z);
                    double cdx = sg_img * wch[10], cdy = sg_img * wch[11], cdz = sg_img * wch[12];
                    double crx = wch[7] - Cx, cry = wch[8] - Cy, crz = wch[9] - Cz;
                    double cbq = -(crx * cdx + cry * cdy + crz * cdz);
                    double ccq = crx * crx + cry * cry + crz * crz - R * R;
                    double cdisc = cbq * cbq - ccq;
                    if (cdisc < 0.0) continue;
                    double chief_path = -(wch[13] + ch_inc + n_img * (cbq + rsign * sqrt(cdisc)));

                    for (int p = 0; p < NP; p++) {
                        double rep[14];
                        int64_t rerr, rvig;
                        walk_plain_coaxial(&sv, S - 1, 0, 1,
                                           r_ep_p * c->pup_x[p], r_ep_p * c->pup_y[p], z0_p,
                                           d0x, d0y, d0z, 3, rep, &ox, &oy, &rerr, &rvig);
                        if (rerr != 0) continue;
                        double inc = n0_abs * (rep[0] * d0x + rep[1] * d0y + (rep[2] + vz[0]) * d0z);
                        double rdx = sg_img * rep[10], rdy = sg_img * rep[11], rdz = sg_img * rep[12];
                        double rx = rep[7] - Cx, ry = rep[8] - Cy, rz = rep[9] - Cz;
                        double bq = -(rx * rdx + ry * rdy + rz * rdz);
                        double cq = rx * rx + ry * ry + rz * rz - R * R;
                        double disc = bq * bq - cq;
                        if (disc < 0.0) continue;
                        double path = -(rep[13] + inc + n_img * (bq + rsign * sqrt(disc)));
                        double opd = (path - chief_path) * inv_lam;
                        if (!isfinite(opd)) continue;
                        double wt = c->pup_w[p] * ww;
                        opd_arr[n_ok] = opd;
                        l_arr[n_ok] = rep[10];
                        m_arr[n_ok] = rep[11];
                        wt_arr[n_ok] = wt;
                        wv_arr[n_ok] = w;
                        n_ok++;
                        sum_w += wt;
                        wp_sum[w] += wt * opd;
                        wp_w[w] += wt;
                        cl += wt * rep[10];
                        cm += wt * rep[11];
                    }
                }
                if (n_ok == 0 || sum_w <= 0.0) { failed = 1; break; }
                cl /= sum_w; cm /= sum_w;
                double piston[32];
                for (int w = 0; w < W; w++) piston[w] = (wp_w[w] > 0.0) ? (wp_sum[w] / wp_w[w]) : 0.0;
                double m00 = 0.0, m01 = 0.0, m11 = 0.0, rhs0 = 0.0, rhs1 = 0.0;
                for (int i = 0; i < n_ok; i++) {
                    double wt = wt_arr[i];
                    double dl = l_arr[i] - cl, dm = m_arr[i] - cm;
                    double r0 = opd_arr[i] - piston[wv_arr[i]];
                    m00 += wt * dl * dl; m01 += wt * dl * dm; m11 += wt * dm * dm;
                    rhs0 += wt * dl * r0; rhs1 += wt * dm * r0;
                }
                double bx = 0.0, by = 0.0;
                double det = m00 * m11 - m01 * m01;
                if (fabs(det) > 1e-30) {
                    bx = (m11 * rhs0 - m01 * rhs1) / det;
                    by = (m00 * rhs1 - m01 * rhs0) / det;
                }
                double swr2 = 0.0;
                for (int i = 0; i < n_ok; i++) {
                    double dl = l_arr[i] - cl, dm = m_arr[i] - cm;
                    double res = (opd_arr[i] - piston[wv_arr[i]]) - (bx * dl + by * dm);
                    swr2 += wt_arr[i] * res * res;
                }
                total_rss_sq += fw * (swr2 / sum_w);
            } else {

                int n_ok = 0;
                double sum_w = 0.0, sx = 0.0, sy = 0.0;
                for (int w = 0; w < W; w++) {
                    double ww = c->wave_weight[w];
                    if (ww <= 0.0) continue;
                    SysView sv = {S, S - 1, 0, 0, c->mode, P, AP, vz, nafter + (size_t)w * S,
                                  c->mirror, c->sign, c->index, NULL, NULL, c->n0[w], c->wave_mm[w]};
                    for (int p = 0; p < NP; p++) {
                        double rep[7], ox, oy;
                        int64_t rerr, rvig;
                        walk_plain_coaxial(&sv, S - 1, 0, 1,
                                           r_ep_p * c->pup_x[p], r_ep_p * c->pup_y[p], z0_p,
                                           d0x, d0y, d0z, 2, rep, &ox, &oy, &rerr, &rvig);
                        if (rerr != 0) { failed = 1; break; }
                        double wt = c->pup_w[p] * ww;
                        l_arr[n_ok] = rep[0];
                        m_arr[n_ok] = rep[1];
                        wt_arr[n_ok] = wt;
                        n_ok++;
                        sum_w += wt;
                        sx += wt * rep[0];
                        sy += wt * rep[1];
                    }
                    if (failed) break;
                }
                if (failed || sum_w <= 0.0) { failed = 1; break; }
                double cx = sx / sum_w, cy = sy / sum_w;
                double swr2 = 0.0;
                for (int i = 0; i < n_ok; i++) {
                    double dx = l_arr[i] - cx, dy = m_arr[i] - cy;
                    if (c->crit_kind == MC_CRIT_SPOT) swr2 += wt_arr[i] * (dx * dx + dy * dy);
                    else if (c->crit_kind == MC_CRIT_SPOT_X) swr2 += wt_arr[i] * (dx * dx);
                    else swr2 += wt_arr[i] * (dy * dy);
                }
                total_rss_sq += fw * (swr2 / sum_w);
            }
        }
        c->out_values[tr] = failed ? NAN : sqrt(total_rss_sq);
    }

    free(P); free(AP); free(thick); free(vz); free(semi); free(nafter); free(nd); free(vd);
    free(opd_arr); free(l_arr); free(m_arr); free(wt_arr); free(wv_arr);
}

static PyObject *py_mc_batch(PyObject *self, PyObject *args) {
    PyObject *d;
    if (!PyArg_ParseTuple(args, "O!", &PyDict_Type, &d)) return NULL;

#define MC_INT(k) (int)PyLong_AsLong(PyDict_GetItemString(d, k))
#define MC_DBL(k) PyFloat_AsDouble(PyDict_GetItemString(d, k))
#define MC_PTR(k, T) ((const T *)PyArray_DATA((PyArrayObject *)PyDict_GetItemString(d, k)))

    int runs = MC_INT("runs");
    int comp_paraxial = MC_INT("comp_paraxial");

    npy_intp vdim[1] = {runs};
    PyArrayObject *vals_a = (PyArrayObject *)PyArray_EMPTY(1, vdim, NPY_FLOAT64, 0);
    PyArrayObject *comp_a = NULL;
    if (comp_paraxial) {
        comp_a = (PyArrayObject *)PyArray_EMPTY(1, vdim, NPY_FLOAT64, 0);
    }
    if (!vals_a || (comp_paraxial && !comp_a)) {
        Py_XDECREF(vals_a); Py_XDECREF(comp_a);
        return PyErr_NoMemory();
    }

    McBatchCtx ctx = {
        runs,
        MC_INT("n_tols"),
        MC_INT("S"), MC_INT("W"), MC_INT("F"),
        MC_INT("primary_wave"), MC_INT("stop_idx"), MC_INT("ap_type"),
        MC_DBL("ap_value"),
        MC_INT("crit_kind"), comp_paraxial, MC_DBL("nominal_focus_err"), MC_DBL("field_max"),
        MC_PTR("wave_um", double), MC_PTR("wave_mm", double), MC_PTR("wave_weight", double), MC_PTR("n0", double),
        MC_PTR("mode", int64_t), MC_PTR("base_P", double), MC_PTR("base_AP", double),
        MC_PTR("base_thick", double), MC_PTR("base_semi", double),
        MC_PTR("mirror", uint8_t), MC_PTR("sign", double), MC_PTR("index", int64_t),
        MC_PTR("base_nafter", double), MC_PTR("is_model", uint8_t),
        MC_PTR("base_nd", double), MC_PTR("base_vd", double), MC_PTR("base_dpgf", double),
        MC_PTR("tol_spec", int64_t), MC_PTR("deviations", double),
        MC_PTR("field_fw", double), MC_PTR("field_dir", double),
        MC_INT("n_pupil"), MC_PTR("pup_x", double), MC_PTR("pup_y", double), MC_PTR("pup_w", double),
        (double *)PyArray_DATA(vals_a),
        comp_a ? (double *)PyArray_DATA(comp_a) : NULL
    };

#undef MC_INT
#undef MC_DBL
#undef MC_PTR

    Py_BEGIN_ALLOW_THREADS
    parallel_for((size_t)runs, 16, mc_batch_chunk, &ctx);
    Py_END_ALLOW_THREADS

    if (comp_a) return Py_BuildValue("(NN)", vals_a, comp_a);
    Py_INCREF(Py_None);
    return Py_BuildValue("(NN)", vals_a, Py_None);
}
