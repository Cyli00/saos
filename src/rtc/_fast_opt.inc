enum {
    V_CURV = 0,
    V_THICK = 1,
    V_CONIC = 2,
    V_PAR = 3,
    V_SEMI = 4,
    V_ND = 5,
    V_VD = 6
};

enum {
    SOLVE_MRH = 0,
    SOLVE_CRH = 1,
    SOLVE_FNO = 2,
    SOLVE_PICKUP = 3,
    SOLVE_POS = 4,
    SOLVE_COMP = 5
};

enum {
    ROP_INERT = 0,
    ROP_TRAC = 1, ROP_TRCX = 2, ROP_TRCY = 3, ROP_TRAR = 4, ROP_TRAX = 5, ROP_TRAY = 6, ROP_TRAD = 7, ROP_TRAE = 8,
    ROP_ANAC = 9, ROP_ANCX = 10, ROP_ANCY = 11, ROP_ANAR = 12, ROP_ANAX = 13, ROP_ANAY = 14,
    ROP_OPDC = 15, ROP_OPDM = 16, ROP_OPDX = 17,
    ROP_EFFL = 18, ROP_WFNO = 19, ROP_ISFN = 20, ROP_TOTR = 21, ROP_TTHI = 22, ROP_EPDI = 23, ROP_ENPP = 24,
    ROP_CTVA = 25, ROP_CVVA = 26, ROP_COVA = 27, ROP_PMVA = 28,
    ROP_BOUND_CENTER = 29,
    ROP_BOUND_EDGE = 30,
    ROP_BOUND_CURV = 31,
    ROP_BOUND_CONIC = 32,
    ROP_BOUND_PARAM = 33,
    ROP_BOUND_OP = 34,
    ROP_RWCE = 35,
    ROP_RWCH = 36
};

enum {
    AP_EPD = 0,
    AP_FNO = 1,
    AP_FLOA = 2
};

typedef struct {
    int wave;
    int ray_start;
    int ray_count;
    double hx, hy;
    double fx, fy;
    double dir_x, dir_y, dir_z;
    int primary_pf;
    int needs_opd;
} PFEntry;

typedef struct {
    int kind;
    int mirrored;
    int axial;
    int mem_start;
    int mem_count;
} GrpEntry;

typedef struct {
    int pf_idx;
    int local_ray;
    int wave;
    double weight;
} GrpMember;

typedef struct {
    int op;
    int i1, i2;
    int pf_idx;
    int local_ray;
    int grp_idx;
    int dir;
    int mode;
    double target;
    double weight;
    double sqrt_w;
    double zone;
    int r_idx;
    int g_start;
    int g_count;
} MeritRowSpec;

typedef struct {
    int row_idx;
    int surf_a;
    int surf_b;
    int kind;
    int param;
    int dir;
    int mode;
    double target;
    double scale;
    double zone;
} BoundSpec;

typedef struct {
    int surf;
    int kind;
    int param;
} VarSpec;

typedef struct {
    int surf;
    int kind;
    int col;
    int param;
    int ref_surf;
    int ref_col;
    double value;
    double scale;
    double offset;
} SolveSpec;

typedef struct {
    int S, W, F, V, N_solves;
    int primary_wave;
    int stop_idx;
    int ap_type;
    double ap_value;
    double field_sx, field_sy;
    double field_max;
    double sdma_percent, sdma_margin;
    int needs_auto_semi;
    int any_opd;

    double *wave_um;
    double *wave_mm;
    double *wave_weight;
    double *n0;

    int64_t *mode;
    double *base_P;
    double *base_AP;
    double *base_thick;
    double *base_semi;
    double *base_mech;
    uint8_t *semi_fixed;
    uint8_t *mech_fixed;
    uint8_t *mirror;
    double *sign;
    int64_t *index;
    double *base_nafter;
    uint8_t *is_model;
    double *base_nd;
    double *base_vd;
    double *base_dpgf;

    VarSpec *vars;
    SolveSpec *solves;

    int rim_n;
    double *rim_hx, *rim_hy, *rim_px, *rim_py;
    double *rim_dir;

    int *batch_n;
    int *batch_offset;
    int total_rays;
    int *ray_wave;
    double *b_px, *b_py, *b_hx, *b_hy;
    double *b_dir;

    int N_pf;
    PFEntry *pfs;

    int N_grp;
    GrpEntry *grps;
    int N_mem;
    GrpMember *mems;

    int N_rows;
    MeritRowSpec *rows;
    int N_r;
    int N_g;
    BoundSpec *bounds;

    double *w_P;
    double *w_AP;
    double *w_thick;
    double *w_vz;
    double *w_semi;
    double *w_mech;
    double *w_nafter;
    double *w_nd;
    double *w_vd;
    int *bind_wave;
    int *bind_ray;
    double *bind_scale;
    double *ray_out;
    int64_t *ray_err;
    int64_t *ray_vig;
    double *ray_opd;
    uint8_t *ray_opd_ok;
    double *pf_C;
    double *pf_R;
    double *pf_rsign;
    double *pf_chief_path;
    double *grp_ref;
    double *row_vals;
    double total_weight;
    double *last_x;
    int has_valid_state;
    double cached_z_ep_p, cached_r_ep_p, cached_z_xp_p, cached_xp_height;
    double cached_effl_p, cached_wfno_p;

    double *j_d_cv, *j_d_th, *j_d_vz, *j_d_na, *j_d_semi, *j_d_mech, *j_d_row_vals;
    double *j_d_curv_cell, *j_d_conic_cell, *j_d_par_cell;
    int64_t *j_l_ptr, *j_l_var, *j_l_col;
    double *j_l_mult;
    int j_max_links;
    int64_t *j_slot_all, *j_slot_ep;
    double *j_ray_t;
    double *j_d_opd;
    double *j_d_grp_ref;
} FastOpt;

static void fast_opt_free(PyObject *capsule) {
    FastOpt *fo = (FastOpt *)PyCapsule_GetPointer(capsule, "rtc.FastOpt");
    if (!fo) return;
    free(fo->wave_um); free(fo->wave_mm); free(fo->wave_weight); free(fo->n0);
    free(fo->mode); free(fo->base_P); free(fo->base_AP); free(fo->base_thick);
    free(fo->base_semi); free(fo->base_mech); free(fo->semi_fixed); free(fo->mech_fixed);
    free(fo->mirror); free(fo->sign); free(fo->index); free(fo->base_nafter);
    free(fo->is_model); free(fo->base_nd); free(fo->base_vd); free(fo->base_dpgf);
    free(fo->vars); free(fo->solves);
    free(fo->rim_hx); free(fo->rim_hy); free(fo->rim_px); free(fo->rim_py); free(fo->rim_dir);
    free(fo->batch_n); free(fo->batch_offset); free(fo->ray_wave);
    free(fo->b_px); free(fo->b_py); free(fo->b_hx); free(fo->b_hy); free(fo->b_dir);
    free(fo->pfs); free(fo->grps); free(fo->mems); free(fo->rows); free(fo->bounds);
    free(fo->w_P); free(fo->w_AP); free(fo->w_thick); free(fo->w_vz);
    free(fo->w_semi); free(fo->w_mech); free(fo->w_nafter); free(fo->w_nd); free(fo->w_vd);
    free(fo->bind_wave); free(fo->bind_ray); free(fo->bind_scale);
    free(fo->ray_out); free(fo->ray_err); free(fo->ray_vig);
    free(fo->ray_opd); free(fo->ray_opd_ok);
    free(fo->pf_C); free(fo->pf_R); free(fo->pf_rsign); free(fo->pf_chief_path);
    free(fo->grp_ref); free(fo->row_vals); free(fo->last_x);
    free(fo->j_d_cv); free(fo->j_d_th); free(fo->j_d_vz); free(fo->j_d_na);
    free(fo->j_d_semi); free(fo->j_d_mech); free(fo->j_d_row_vals);
    free(fo->j_d_curv_cell); free(fo->j_d_conic_cell); free(fo->j_d_par_cell);
    free(fo->j_l_ptr); free(fo->j_l_var); free(fo->j_l_col); free(fo->j_l_mult);
    free(fo->j_slot_all); free(fo->j_slot_ep);
    free(fo->j_ray_t); free(fo->j_d_opd); free(fo->j_d_grp_ref);
    free(fo);
}

static inline double model_disp(double w, double nd, double vd, double dpgf) {
    if (vd <= 0.0) return nd;
    double p = (0.6438 - 0.001682 * vd) + dpgf;
    double q = (nd - 1.0) / vd;
    return (((8.84931 * p - 7.12849) * q + nd)
            + (4.95284 - 6.91677 * p) * q / w
            + (0.454415 * p - 0.202244) * q / (sqrt(w) * w * w * w));
}

static inline void model_disp_deriv(double w, double nd, double vd, double dpgf,
                                    double *dnd, double *dvd) {
    if (vd <= 0.0) { *dnd = 1.0; *dvd = 0.0; return; }
    double p = (0.6438 - 0.001682 * vd) + dpgf;
    double dp_dvd = -0.001682;
    double q = (nd - 1.0) / vd;
    double dq_dnd = 1.0 / vd;
    double dq_dvd = -(nd - 1.0) / (vd * vd);
    double inv_w = 1.0 / w;
    double inv_w35 = 1.0 / (sqrt(w) * w * w * w);
    double c1 = 8.84931 * p - 7.12849;
    double c2 = (4.95284 - 6.91677 * p) * inv_w;
    double c3 = (0.454415 * p - 0.202244) * inv_w35;
    double sum_c = c1 + c2 + c3;
    double dsum_dp = 8.84931 - 6.91677 * inv_w + 0.454415 * inv_w35;
    *dnd = 1.0 + sum_c * dq_dnd;
    *dvd = sum_c * dq_dvd + q * dsum_dp * dp_dvd;
}

static inline double vertex_curv_row(const double *row) {
    return row[COL_CY] + 2.0 * row[COL_EVEN];
}

static inline void paraxial_trace_val(int S, const double *P, const double *thick,
                                      const double *nafter, double n0,
                                      double y0, double u0,
                                      double *hy_out, double *ub_out, double *ua_out) {
    double y = y0, u = u0, n = n0;
    for (int k = 0; k < S; k++) {
        if (k > 0) y += u * thick[k - 1];
        const double *row = P + (size_t)k * ROW_WIDTH;
        double n2 = nafter[k];
        double ua;
        if (row[COL_FOCAL] != 0.0) {
            ua = (n * u - y / row[COL_FOCAL]) / n2;
        } else {
            double power = vertex_curv_row(row) * (n2 - n);
            ua = (n * u - y * power) / n2;
        }
        hy_out[k] = y;
        ub_out[k] = u;
        ua_out[k] = ua;
        u = ua;
        n = n2;
    }
}

static inline void paraxial_trace_dual(int S, int V, const double *P, const double *thick,
                                       const double *nafter, double n0,
                                       const double *d_cv, const double *d_th, const double *d_na,
                                       double y0, double u0,
                                       double *hy_v, double *ua_v,
                                       double *d_hy, double *d_ua) {
    double y = y0, u = u0, n = n0;
    double dy[256], du[256], dn[256];
    for (int j = 0; j < V; j++) { dy[j] = 0.0; du[j] = 0.0; dn[j] = 0.0; }
    for (int k = 0; k < S; k++) {
        if (k > 0) {
            double tprev = thick[k - 1];
            const double *dtp = d_th + (size_t)(k - 1) * V;
            for (int j = 0; j < V; j++) {
                dy[j] += du[j] * tprev + u * dtp[j];
            }
            y += u * tprev;
        }
        const double *row = P + (size_t)k * ROW_WIDTH;
        double n2 = nafter[k];
        double inv_n2 = 1.0 / n2;
        const double *dna2 = d_na + (size_t)k * V;
        double ua;
        if (row[COL_FOCAL] != 0.0) {
            double inv_f = 1.0 / row[COL_FOCAL];
            ua = (n * u - y * inv_f) * inv_n2;
            for (int j = 0; j < V; j++) {
                double num_d = dn[j] * u + n * du[j] - dy[j] * inv_f;
                du[j] = (num_d - ua * dna2[j]) * inv_n2;
            }
        } else {
            double cv = vertex_curv_row(row);
            double dn_mat = n2 - n;
            double power = cv * dn_mat;
            ua = (n * u - y * power) * inv_n2;
            const double *dcvk = d_cv + (size_t)k * V;
            for (int j = 0; j < V; j++) {
                double dpow = dcvk[j] * dn_mat + cv * (dna2[j] - dn[j]);
                double num_d = dn[j] * u + n * du[j] - (dy[j] * power + y * dpow);
                du[j] = (num_d - ua * dna2[j]) * inv_n2;
            }
        }
        hy_v[k] = y;
        ua_v[k] = ua;
        memcpy(d_hy + (size_t)k * V, dy, (size_t)V * sizeof(double));
        memcpy(d_ua + (size_t)k * V, du, (size_t)V * sizeof(double));
        u = ua;
        n = n2;
        memcpy(dn, dna2, (size_t)V * sizeof(double));
    }
}

static inline void compute_pupils_val(const FastOpt *fo, int w,
                                      double *z_ep, double *r_ep, double *effl_out, double *wfno_out) {
    const int S = fo->S;
    const double *na = fo->w_nafter + (size_t)w * S;
    double hy1[256], ub1[256], ua1[256];
    double hy2[256], ub2[256], ua2[256];
    paraxial_trace_val(S, fo->w_P, fo->w_thick, na, fo->n0[w], 1.0, 0.0, hy1, ub1, ua1);
    paraxial_trace_val(S, fo->w_P, fo->w_thick, na, fo->n0[w], 0.0, 1.0, hy2, ub2, ua2);
    int st = fo->stop_idx;
    double A = hy1[st], B = hy2[st];
    *z_ep = (fabs(A) > 1e-12) ? (B / A) : INFINITY;
    double u_img = (S >= 2) ? ua1[S - 2] : ua1[S - 1];
    double n_img = (S >= 2) ? fabs(na[S - 2]) : 1.0;
    double effl = (fabs(u_img) > 1e-15) ? (-1.0 / (n_img * u_img)) : INFINITY;
    if (effl_out) *effl_out = effl;
    double r;
    if (fo->ap_type == AP_EPD) {
        r = 0.5 * fo->ap_value;
    } else if (fo->ap_type == AP_FNO) {
        r = 1.0 / (2.0 * fo->ap_value * n_img * fabs(u_img));
    } else {
        double stop_semi = fo->w_semi[st];
        r = (fabs(A) > 1e-12) ? (stop_semi / fabs(A)) : NAN;
    }
    *r_ep = r;
    if (wfno_out) {
        *wfno_out = 1.0 / (2.0 * n_img * fabs(r * u_img));
    }
}

static inline double compute_effl_real(const FastOpt *fo, int w, double r_ep) {
    const int S = fo->S;
    const double *na = fo->w_nafter + (size_t)w * S;
    double epd = 2.0 * r_ep;
    double h = 1e-4 * ((isfinite(epd) && epd > 0.0) ? epd : 1.0);
    SysView sv = {S, S - 1, 0, 0, fo->mode, fo->w_P, fo->w_AP, fo->w_vz,
                  na, fo->mirror, fo->sign, fo->index,
                  NULL, NULL, fo->n0[w], fo->wave_mm[w]};
    double out[256 * 7];
    double ox, oy;
    int64_t err = 0, vig = 0;
    walk_plain_coaxial(&sv, S - 1, 0, 1, 0.0, h, 0.0, 0.0, 0.0, 1.0, 1, out, &ox, &oy, &err, &vig);
    if (err != 0 || S < 2) return NAN;
    const double *s_prev = out + (size_t)(S - 2) * 7;
    double m = s_prev[4], n = s_prev[5];
    if (m == 0.0) return INFINITY;
    double n_img = fabs(na[S - 2]);
    return -h * fabs(n) * fo->sign[S - 2] / (m * n_img);
}

static inline double edge_effective_height(const FastOpt *fo, int s, int mode, double scale, int *out_src) {
    double semi = fo->w_semi[s];
    int fixed_ap = 0;
    if (!mode) {
        const double *ap = fo->w_AP + (size_t)s * 7;
        if ((int)ap[0] == 1 && ap[1] == 0.0 && ap[3] == 0.0 && ap[4] == 0.0 && ap[2] > 0.0 && ap[2] < semi) {
            semi = ap[2];
            fixed_ap = 1;
        }
    }
    double r = mode ? semi : fo->w_mech[s];
    if (r < semi) {
        if (out_src) *out_src = 1;
        return r * scale;
    }
    if (out_src) *out_src = fixed_ap ? 2 : 0;
    return semi * scale;
}

static inline double compute_real_exit_pos(const FastOpt *fo, double z_ep_p, double *out_height) {
    int pw = fo->primary_wave;
    int S = fo->S;
    if (!isfinite(z_ep_p)) return -INFINITY;
    SysView sv = {S, S - 1, 0, 0, fo->mode, fo->w_P, fo->w_AP, fo->w_vz,
                  fo->w_nafter + (size_t)pw * S, fo->mirror, fo->sign, fo->index,
                  NULL, NULL, fo->n0[pw], fo->wave_mm[pw]};
    double height = 0.01;
    double ep[7], ox, oy;
    int64_t err, vig;
    for (int attempt = 0; attempt < 10; attempt++) {
        double sl = tan(height * (M_PI / 180.0));
        double inv = 1.0 / sqrt(sl * sl + 1.0);
        walk_plain_coaxial(&sv, S - 1, 0, 1, 0.0, 0.0, z_ep_p, 0.0, sl * inv, inv, 2, ep, &ox, &oy, &err, &vig);
        double cosine = 1.0 - 2.0 * (ep[3] * ep[3] + ep[4] * ep[4]);
        if (err == 0 && cosine >= 0.9999) break;
        height *= 0.1;
    }
    if (fo->field_max > 0.0 && fo->field_max < height) {
        height = fo->field_max;
        double sl = tan(height * (M_PI / 180.0));
        double inv = 1.0 / sqrt(sl * sl + 1.0);
        walk_plain_coaxial(&sv, S - 1, 0, 1, 0.0, 0.0, z_ep_p, 0.0, sl * inv, inv, 2, ep, &ox, &oy, &err, &vig);
    }
    if (out_height) *out_height = height;
    if (err != 0 || ep[4] == 0.0) return -INFINITY;
    return ep[2] - ep[1] * ep[5] / ep[4];
}

static int fast_opt_apply_and_solve(FastOpt *fo, const double *x) {
    const int S = fo->S, W = fo->W, V = fo->V;
    memcpy(fo->w_P, fo->base_P, (size_t)S * ROW_WIDTH * sizeof(double));
    memcpy(fo->w_AP, fo->base_AP, (size_t)S * 7 * sizeof(double));
    memcpy(fo->w_thick, fo->base_thick, (size_t)S * sizeof(double));
    memcpy(fo->w_semi, fo->base_semi, (size_t)S * sizeof(double));
    memcpy(fo->w_mech, fo->base_mech, (size_t)S * sizeof(double));
    memcpy(fo->w_nafter, fo->base_nafter, (size_t)W * S * sizeof(double));
    memcpy(fo->w_nd, fo->base_nd, (size_t)S * sizeof(double));
    memcpy(fo->w_vd, fo->base_vd, (size_t)S * sizeof(double));

    int model_dirty = 0;
    for (int j = 0; j < V; j++) {
        int k = fo->vars[j].surf;
        int kind = fo->vars[j].kind;
        double val = x[j];
        if (!isfinite(val)) return 0;
        double *row = fo->w_P + (size_t)k * ROW_WIDTH;
        if (kind == V_CURV) {
            row[COL_CX] = val;
            row[COL_CY] = val;
        } else if (kind == V_THICK) {
            fo->w_thick[k] = val;
        } else if (kind == V_CONIC) {
            row[COL_KX] = val;
            row[COL_KY] = val;
        } else if (kind == V_PAR) {
            int p = fo->vars[j].param;
            row[COL_EVEN + p - 1] = val;
            double any = 0.0;
            for (int e = 0; e < 8; e++) if (row[COL_EVEN + e] != 0.0) { any = 1.0; break; }
            row[COL_HAS_EVEN] = any;
        } else if (kind == V_SEMI) {
            if (val <= 0.0) return 0;
            fo->w_semi[k] = val;
            if ((int)fo->w_AP[(size_t)k * 7] == 10) fo->w_AP[(size_t)k * 7 + 5] = val;
        } else if (kind == V_ND) {
            if (val <= 0.0) return 0;
            fo->w_nd[k] = val;
            model_dirty = 1;
        } else if (kind == V_VD) {
            if (val < 0.0) return 0;
            fo->w_vd[k] = val;
            model_dirty = 1;
        }
    }

    if (model_dirty) {
        for (int k = 0; k < S; k++) {
            if (!fo->is_model[k]) continue;
            double nd = fo->w_nd[k], vd = fo->w_vd[k], dpgf = fo->base_dpgf[k];
            for (int w = 0; w < W; w++) {
                double n_val = model_disp(fo->wave_um[w], nd, vd, dpgf);
                if (!isfinite(n_val) || n_val <= 0.0) return 0;
                fo->w_nafter[(size_t)w * S + k] = fo->sign[k] * n_val;
                for (int m = k + 1; m < S; m++) {
                    if (!fo->mirror[m]) break;
                    fo->w_nafter[(size_t)w * S + m] = fo->sign[m] * n_val;
                }
            }
        }
    }

    for (int si = 0; si < fo->N_solves; si++) {
        const SolveSpec *sv = &fo->solves[si];
        int k = sv->surf;
        if (sv->kind == SOLVE_PICKUP) {
            int r = sv->ref_surf;
            double src = 0.0;
            if (sv->ref_col == 0) src = fo->w_P[(size_t)r * ROW_WIDTH + COL_CY];
            else if (sv->ref_col == 1) src = fo->w_thick[r];
            else if (sv->ref_col == 2) src = fo->w_P[(size_t)r * ROW_WIDTH + COL_KY];
            else src = fo->w_P[(size_t)r * ROW_WIDTH + COL_EVEN + sv->param - 1];
            double outv = sv->scale * src + sv->offset;
            if (sv->col == 0) { fo->w_P[(size_t)k * ROW_WIDTH + COL_CX] = outv; fo->w_P[(size_t)k * ROW_WIDTH + COL_CY] = outv; }
            else if (sv->col == 1) fo->w_thick[k] = outv;
            else if (sv->col == 2) { fo->w_P[(size_t)k * ROW_WIDTH + COL_KX] = outv; fo->w_P[(size_t)k * ROW_WIDTH + COL_KY] = outv; }
            else { fo->w_P[(size_t)k * ROW_WIDTH + COL_EVEN + sv->param - 1] = outv; }
        } else if (sv->kind == SOLVE_COMP) {
            fo->w_thick[k] = -fo->w_thick[sv->ref_surf] + sv->value;
        } else if (sv->kind == SOLVE_POS) {
            double ssum = 0.0;
            int lo = sv->ref_surf <= k ? sv->ref_surf : k + 1;
            int hi = sv->ref_surf <= k ? k : sv->ref_surf;
            for (int m = lo; m < hi; m++) ssum += fo->w_thick[m];
            fo->w_thick[k] = sv->value - ssum;
        } else if (sv->kind == SOLVE_MRH || sv->kind == SOLVE_CRH) {
            double z_ep, r_ep;
            compute_pupils_val(fo, fo->primary_wave, &z_ep, &r_ep, NULL, NULL);
            const double *na = fo->w_nafter + (size_t)fo->primary_wave * S;
            double hy[256], ub[256], ua[256];
            if (sv->kind == SOLVE_MRH) {
                paraxial_trace_val(S, fo->w_P, fo->w_thick, na, fo->n0[fo->primary_wave], r_ep, 0.0, hy, ub, ua);
            } else {
                double u0 = tan(fo->field_sy * (M_PI / 180.0));
                paraxial_trace_val(S, fo->w_P, fo->w_thick, na, fo->n0[fo->primary_wave], -z_ep * u0, u0, hy, ub, ua);
            }
            if (fabs(ua[k]) < 1e-15) return 0;
            fo->w_thick[k] = (sv->value - hy[k]) / ua[k];
        } else if (sv->kind == SOLVE_FNO) {
            double z_ep, r_ep;
            compute_pupils_val(fo, fo->primary_wave, &z_ep, &r_ep, NULL, NULL);
            const double *na = fo->w_nafter + (size_t)fo->primary_wave * S;
            double hy[256], ub[256], ua[256];
            paraxial_trace_val(S, fo->w_P, fo->w_thick, na, fo->n0[fo->primary_wave], r_ep, 0.0, hy, ub, ua);
            double n1 = k > 0 ? na[k - 1] : fo->n0[fo->primary_wave];
            double n2 = na[k];
            double denom = (n2 - n1) * hy[k];
            if (fabs(denom) < 1e-15) return 0;
            double angle = (-0.5 / sv->value) * (n2 >= 0.0 ? 1.0 : -1.0);
            double c = (n1 * ub[k] - n2 * angle) / denom * (1.0 - pow(1.0 - (n2 >= 0.0 ? 1.0 : -1.0) / n2, 10));
            fo->w_P[(size_t)k * ROW_WIDTH + COL_CX] = c;
            fo->w_P[(size_t)k * ROW_WIDTH + COL_CY] = c;
        }
    }

    double z = 0.0;
    for (int k = 0; k < S; k++) {
        fo->w_vz[k] = z;
        if (isfinite(fo->w_thick[k])) z += fo->w_thick[k];
    }

    compute_pupils_val(fo, fo->primary_wave, &fo->cached_z_ep_p, &fo->cached_r_ep_p,
                       &fo->cached_effl_p, &fo->cached_wfno_p);
    if (!isfinite(fo->cached_r_ep_p)) return 0;

    if (fo->needs_auto_semi) {
        double best[256];
        for (int k = 0; k < S; k++) { best[k] = 0.0; fo->bind_wave[k] = -1; fo->bind_ray[k] = -1; fo->bind_scale[k] = 1.0; }
        double z0 = isfinite(fo->cached_z_ep_p) ? fo->cached_z_ep_p : 0.0;
        double r_ep = fo->cached_r_ep_p;
        int total_rim = W * fo->rim_n;
        double bx[PKT], by[PKT], bz[PKT], bdir[PKT * 3];
        double pkt_out[PKT * 256 * 7];
        int64_t pkt_err[PKT], pkt_vig[PKT];
        for (int p = 0; p < PKT; p++) bz[p] = z0;
        double rim_out[256 * 7];
        for (int w = 0; w < W; w++) {
            SysView sv = {S, S - 1, 0, 0, fo->mode, fo->w_P, fo->w_AP, fo->w_vz,
                          fo->w_nafter + (size_t)w * S, fo->mirror, fo->sign, fo->index,
                          NULL, NULL, fo->n0[w], fo->wave_mm[w]};
            int r = 0;
            if (S <= 256 && fo->rim_n >= PKT && sys_is_packet_eligible(&sv, S - 1)) {
                for (; r + PKT <= fo->rim_n; r += PKT) {
                    for (int p = 0; p < PKT; p++) {
                        bx[p] = r_ep * fo->rim_px[r + p];
                        by[p] = r_ep * fo->rim_py[r + p];
                        bdir[p * 3 + 0] = fo->rim_dir[(r + p) * 3 + 0];
                        bdir[p * 3 + 1] = fo->rim_dir[(r + p) * 3 + 1];
                        bdir[p * 3 + 2] = fo->rim_dir[(r + p) * 3 + 2];
                    }
                    walk_packet8_coaxial(&sv, S - 1, 1, bx, by, bz, bdir, pkt_out, pkt_err, pkt_vig, 0);
                    for (int p = 0; p < PKT; p++) {
                        int rr = r + p;
                        const double *ro = pkt_out + (size_t)p * S * 7;
                        int64_t err = pkt_err[p];
                        for (int k = 0; k < S; k++) {
                            int64_t sidx = fo->index[k];
                            if (err == 0 || llabs(err) > sidx) {
                                double rx = ro[k * 7], ry = ro[k * 7 + 1];
                                double rad = hypot(rx, ry);
                                if (isfinite(rad) && rad > best[k]) {
                                    best[k] = rad;
                                    fo->bind_wave[k] = w;
                                    fo->bind_ray[k] = rr;
                                    fo->bind_scale[k] = 1.0;
                                }
                            }
                        }
                        if (err != 0) {
                            double px_base = fo->rim_px[rr], py_base = fo->rim_py[rr];
                            double dx = fo->rim_dir[rr * 3], dy = fo->rim_dir[rr * 3 + 1], dz = fo->rim_dir[rr * 3 + 2];
                            for (int retry = 1; retry < 20; retry++) {
                                double scale = 1.0 - 0.05 * (double)retry;
                                double ox, oy;
                                int64_t rerr, rvig;
                                walk_plain_coaxial(&sv, S - 1, 0, 1,
                                                   r_ep * scale * px_base, r_ep * scale * py_base, z0,
                                                   dx, dy, dz, 1, rim_out, &ox, &oy, &rerr, &rvig);
                                for (int k = 0; k < S; k++) {
                                    int64_t sidx = fo->index[k];
                                    if (rerr == 0 || llabs(rerr) > sidx) {
                                        double rx = rim_out[k * 7], ry = rim_out[k * 7 + 1];
                                        double rad = hypot(rx, ry);
                                        if (isfinite(rad) && rad > best[k]) {
                                            best[k] = rad;
                                            fo->bind_wave[k] = w;
                                            fo->bind_ray[k] = rr;
                                            fo->bind_scale[k] = scale;
                                        }
                                    }
                                }
                                if (rerr == 0) break;
                            }
                        }
                    }
                }
            }
            (void)total_rim;
            for (; r < fo->rim_n; r++) {
                double px_base = fo->rim_px[r], py_base = fo->rim_py[r];
                double dx = fo->rim_dir[r * 3], dy = fo->rim_dir[r * 3 + 1], dz = fo->rim_dir[r * 3 + 2];
                for (int retry = 0; retry < 20; retry++) {
                    double scale = 1.0 - 0.05 * (double)retry;
                    double ox, oy;
                    int64_t err, vig;
                    walk_plain_coaxial(&sv, S - 1, 0, 1,
                                       r_ep * scale * px_base, r_ep * scale * py_base, z0,
                                       dx, dy, dz, 1, rim_out, &ox, &oy, &err, &vig);
                    for (int k = 0; k < S; k++) {
                        int64_t sidx = fo->index[k];
                        if (err == 0 || llabs(err) > sidx) {
                            double rx = rim_out[k * 7], ry = rim_out[k * 7 + 1];
                            double rad = hypot(rx, ry);
                            if (isfinite(rad) && rad > best[k]) {
                                best[k] = rad;
                                fo->bind_wave[k] = w;
                                fo->bind_ray[k] = r;
                                fo->bind_scale[k] = scale;
                            }
                        }
                    }
                    if (err == 0) break;
                }
            }
        }
        double mul = 1.0 + 0.01 * fabs(fo->sdma_percent);
        double marg = fabs(fo->sdma_margin);
        for (int k = 0; k < S; k++) {
            if (!fo->semi_fixed[k]) {
                double val = (k == fo->stop_idx || k == S - 1) ? best[k] : (best[k] * mul + marg);
                fo->w_semi[k] = val;
                if (!fo->mech_fixed[k]) fo->w_mech[k] = val;
                if ((int)fo->w_AP[(size_t)k * 7] == 10) fo->w_AP[(size_t)k * 7 + 5] = val;
            }
        }
    }
    return 1;
}

typedef struct {
    FastOpt *fo;
    double r_ep;
    double z0;
} EvalRayCtx;

static void eval_rays_chunk(void *vctx, size_t start, size_t end) {
    const EvalRayCtx *c = (const EvalRayCtx *)vctx;
    FastOpt *fo = c->fo;
    const int S = fo->S;
    const double r_ep = c->r_ep;
    const double z0 = c->z0;
    size_t gi = start;
    while (gi < end) {
        int w = fo->ray_wave[gi];
        size_t wend = gi + 1;
        while (wend < end && fo->ray_wave[wend] == w) wend++;
        SysView sv = {S, S - 1, 0, 0, fo->mode, fo->w_P, fo->w_AP, fo->w_vz,
                      fo->w_nafter + (size_t)w * S, fo->mirror, fo->sign, fo->index,
                      NULL, NULL, fo->n0[w], fo->wave_mm[w]};
        if (wend - gi >= PKT && sys_is_packet_eligible(&sv, S - 1)) {
            double bx[PKT], by[PKT], bz[PKT];
            for (int p = 0; p < PKT; p++) bz[p] = z0;
            for (; gi + PKT <= wend; gi += PKT) {
                for (int p = 0; p < PKT; p++) {
                    bx[p] = r_ep * fo->b_px[gi + p];
                    by[p] = r_ep * fo->b_py[gi + p];
                }
                walk_packet8_coaxial(&sv, S - 1, 3, bx, by, bz, fo->b_dir + gi * 3,
                                     fo->ray_out + gi * 14, fo->ray_err + gi, fo->ray_vig + gi, 0);
            }
        }
        for (; gi < wend; gi++) {
            double ox, oy;
            walk_plain_coaxial(&sv, S - 1, 0, 1,
                               r_ep * fo->b_px[gi], r_ep * fo->b_py[gi], z0,
                               fo->b_dir[gi * 3], fo->b_dir[gi * 3 + 1], fo->b_dir[gi * 3 + 2],
                               3, fo->ray_out + gi * 14,
                               &ox, &oy, &fo->ray_err[gi], &fo->ray_vig[gi]);
        }
    }
}

static int fast_opt_eval_core(FastOpt *fo, const double *x, double *out_r, double *out_g,
                              double *out_vals, double *out_merit) {
    if (!fast_opt_apply_and_solve(fo, x)) {
        fo->has_valid_state = 0;
        return 0;
    }

    const int S = fo->S, W = fo->W;
    const double z_ep_p = fo->cached_z_ep_p;
    const double r_ep_p = fo->cached_r_ep_p;
    const double effl_p = fo->cached_effl_p;
    const double wfno_p = fo->cached_wfno_p;
    const double z0 = isfinite(z_ep_p) ? z_ep_p : 0.0;

    if (fo->any_opd) {
        fo->cached_z_xp_p = compute_real_exit_pos(fo, z_ep_p, &fo->cached_xp_height);
    } else {
        fo->cached_z_xp_p = NAN;
        fo->cached_xp_height = 0.01;
    }
    const double z_xp_p = fo->cached_z_xp_p;

    if (fo->total_rays > 0) {
        EvalRayCtx ectx = {fo, r_ep_p, z0};
        parallel_for((size_t)fo->total_rays, 16, eval_rays_chunk, &ectx);
    }

    for (int pfi = 0; pfi < fo->N_pf; pfi++) {
        const PFEntry *pf = &fo->pfs[pfi];
        if (!pf->needs_opd) continue;
        const PFEntry *ppf = &fo->pfs[pf->primary_pf];
        int pc = ppf->ray_start;
        if (fo->ray_err[pc] != 0 || !isfinite(z_xp_p)) {
            for (int r = 0; r < pf->ray_count; r++) {
                fo->ray_opd[pf->ray_start + r] = NAN;
                fo->ray_opd_ok[pf->ray_start + r] = 0;
            }
            continue;
        }
        const double *pc_img = fo->ray_out + (size_t)pc * 14 + 7;
        double Cx = pc_img[0], Cy = pc_img[1], Cz = pc_img[2];
        double sg_img = fo->sign[S - 1];
        double chief_n = sg_img * pc_img[5];
        if (fabs(chief_n) < 1e-14) {
            for (int r = 0; r < pf->ray_count; r++) {
                fo->ray_opd[pf->ray_start + r] = NAN;
                fo->ray_opd_ok[pf->ray_start + r] = 0;
            }
            continue;
        }
        double R = fabs(z_xp_p / chief_n);
        double rsign = (z_xp_p * chief_n > 0.0) ? 1.0 : -1.0;
        fo->pf_C[pfi * 3] = Cx; fo->pf_C[pfi * 3 + 1] = Cy; fo->pf_C[pfi * 3 + 2] = Cz;
        fo->pf_R[pfi] = R; fo->pf_rsign[pfi] = rsign;

        int w = pf->wave;
        double n0_abs = fabs(fo->n0[w]);
        double n_img = fabs(fo->w_nafter[(size_t)w * S + S - 1]);
        double inv_lam = 1.0 / fo->wave_mm[w];
        double d0x = pf->dir_x, d0y = pf->dir_y, d0z = pf->dir_z;
        double vz0 = fo->w_vz[0];

        double chief_path = NAN;
        for (int r = 0; r < pf->ray_count; r++) {
            int gi = pf->ray_start + r;
            if (fo->ray_err[gi] != 0) {
                fo->ray_opd[gi] = NAN; fo->ray_opd_ok[gi] = 0; continue;
            }
            const double *s0 = fo->ray_out + (size_t)gi * 14;
            const double *si = s0 + 7;
            double inc = n0_abs * (s0[0] * d0x + s0[1] * d0y + (s0[2] + vz0) * d0z);
            double opl = si[6] + inc;
            double dx = sg_img * si[3], dy = sg_img * si[4], dz = sg_img * si[5];
            double rx = si[0] - Cx, ry = si[1] - Cy, rz = si[2] - Cz;
            double bq = -(rx * dx + ry * dy + rz * dz);
            double cq = rx * rx + ry * ry + rz * rz - R * R;
            double disc = bq * bq - cq;
            if (disc < 0.0) {
                fo->ray_opd[gi] = NAN; fo->ray_opd_ok[gi] = 0; continue;
            }
            double s_dist = bq + rsign * sqrt(disc);
            double path = -(opl + n_img * s_dist);
            if (r == 0) {
                chief_path = path;
                fo->pf_chief_path[pfi] = path;
            }
            double opd = (path - chief_path) * inv_lam;
            fo->ray_opd[gi] = opd;
            fo->ray_opd_ok[gi] = isfinite(opd) ? 1 : 0;
        }
    }

    const int gr_stride = W + 3;
    for (int g = 0; g < fo->N_grp; g++) {
        const GrpEntry *ge = &fo->grps[g];
        double *ref = fo->grp_ref + (size_t)g * gr_stride;
        double sum_w = 0.0;
        int valid_cnt = 0;
        for (int m = 0; m < ge->mem_count; m++) {
            const GrpMember *gm = &fo->mems[ge->mem_start + m];
            int gi = fo->pfs[gm->pf_idx].ray_start + gm->local_ray;
            int ok = (ge->kind >= 2) ? (fo->ray_opd_ok[gi] != 0) : (fo->ray_err[gi] == 0);
            if (ok) { sum_w += gm->weight; valid_cnt++; }
        }
        if (valid_cnt == 0) { fo->has_valid_state = 0; return 0; }
        int use_ones = (sum_w <= 0.0);
        if (use_ones) sum_w = (double)valid_cnt;

        if (ge->kind == 0 || ge->kind == 1) {
            int col_x = (ge->kind == 0) ? 0 : 3;
            int col_y = (ge->kind == 0) ? 1 : 4;
            double sx = 0.0, sy = 0.0;
            for (int m = 0; m < ge->mem_count; m++) {
                const GrpMember *gm = &fo->mems[ge->mem_start + m];
                int gi = fo->pfs[gm->pf_idx].ray_start + gm->local_ray;
                if (fo->ray_err[gi] != 0) continue;
                double wt = use_ones ? 1.0 : gm->weight;
                const double *si = fo->ray_out + (size_t)gi * 14 + 7;
                sx += wt * si[col_x];
                sy += wt * si[col_y];
            }
            ref[0] = ge->mirrored ? 0.0 : (sx / sum_w);
            ref[1] = (ge->mirrored && ge->axial) ? 0.0 : (sy / sum_w);
        } else if (ge->kind == 2) {
            double sopd = 0.0;
            for (int m = 0; m < ge->mem_count; m++) {
                const GrpMember *gm = &fo->mems[ge->mem_start + m];
                int gi = fo->pfs[gm->pf_idx].ray_start + gm->local_ray;
                if (!fo->ray_opd_ok[gi]) continue;
                double wt = use_ones ? 1.0 : gm->weight;
                sopd += wt * fo->ray_opd[gi];
            }
            ref[0] = sopd / sum_w;
            ref[1] = 0.0; ref[2] = 0.0;
        } else if (ge->kind == 4) {
            double wp_sum[32], wp_w[32];
            int wp_cnt[32];
            for (int w = 0; w < W; w++) { wp_sum[w] = 0.0; wp_w[w] = 0.0; wp_cnt[w] = 0; }
            for (int m = 0; m < ge->mem_count; m++) {
                const GrpMember *gm = &fo->mems[ge->mem_start + m];
                int gi = fo->pfs[gm->pf_idx].ray_start + gm->local_ray;
                if (!fo->ray_opd_ok[gi]) continue;
                double wt = use_ones ? 1.0 : gm->weight;
                int w = gm->wave;
                wp_sum[w] += wt * fo->ray_opd[gi];
                wp_w[w] += wt;
                wp_cnt[w]++;
            }
            ref[0] = 0.0; ref[1] = 0.0; ref[2] = 0.0;
            for (int w = 0; w < W; w++) {
                if (wp_w[w] > 0.0) ref[3 + w] = wp_sum[w] / wp_w[w];
                else if (wp_cnt[w] > 0) {
                    double s0 = 0.0;
                    for (int m = 0; m < ge->mem_count; m++) {
                        const GrpMember *gm = &fo->mems[ge->mem_start + m];
                        if (gm->wave != w) continue;
                        int gi = fo->pfs[gm->pf_idx].ray_start + gm->local_ray;
                        if (fo->ray_opd_ok[gi]) s0 += fo->ray_opd[gi];
                    }
                    ref[3 + w] = s0 / (double)wp_cnt[w];
                } else ref[3 + w] = 0.0;
            }
        } else {
            double wp_sum[32], wp_w[32];
            int wp_cnt[32];
            for (int w = 0; w < W; w++) { wp_sum[w] = 0.0; wp_w[w] = 0.0; wp_cnt[w] = 0; }
            double cl = 0.0, cm = 0.0;
            for (int m = 0; m < ge->mem_count; m++) {
                const GrpMember *gm = &fo->mems[ge->mem_start + m];
                int gi = fo->pfs[gm->pf_idx].ray_start + gm->local_ray;
                if (!fo->ray_opd_ok[gi]) continue;
                double wt = use_ones ? 1.0 : gm->weight;
                int w = gm->wave;
                wp_sum[w] += wt * fo->ray_opd[gi];
                wp_w[w] += wt;
                wp_cnt[w]++;
                const double *si = fo->ray_out + (size_t)gi * 14 + 7;
                cl += wt * si[3];
                cm += wt * si[4];
            }
            cl /= sum_w; cm /= sum_w;
            double piston[32];
            for (int w = 0; w < W; w++) {
                if (wp_w[w] > 0.0) piston[w] = wp_sum[w] / wp_w[w];
                else if (wp_cnt[w] > 0) {
                    double s0 = 0.0;
                    for (int m = 0; m < ge->mem_count; m++) {
                        const GrpMember *gm = &fo->mems[ge->mem_start + m];
                        if (gm->wave != w) continue;
                        int gi = fo->pfs[gm->pf_idx].ray_start + gm->local_ray;
                        if (fo->ray_opd_ok[gi]) s0 += fo->ray_opd[gi];
                    }
                    piston[w] = s0 / (double)wp_cnt[w];
                } else piston[w] = 0.0;
            }
            double m00 = 0.0, m01 = 0.0, m11 = 0.0, rhs0 = 0.0, rhs1 = 0.0;
            for (int m = 0; m < ge->mem_count; m++) {
                const GrpMember *gm = &fo->mems[ge->mem_start + m];
                int gi = fo->pfs[gm->pf_idx].ray_start + gm->local_ray;
                if (!fo->ray_opd_ok[gi]) continue;
                double wt = use_ones ? 1.0 : gm->weight;
                const double *si = fo->ray_out + (size_t)gi * 14 + 7;
                double dl = ge->mirrored ? 0.0 : (si[3] - cl);
                double dm = (ge->mirrored && ge->axial) ? 0.0 : (si[4] - cm);
                double op = fo->ray_opd[gi] - piston[gm->wave];
                m00 += wt * dl * dl;
                m01 += wt * dl * dm;
                m11 += wt * dm * dm;
                rhs0 += wt * dl * op;
                rhs1 += wt * dm * op;
            }
            double bx = 0.0, by = 0.0;
            if (ge->mirrored && ge->axial) {
                bx = 0.0; by = 0.0;
            } else if (ge->mirrored) {
                bx = 0.0;
                by = (m11 > 1e-30) ? (rhs1 / m11) : 0.0;
            } else {
                double det = m00 * m11 - m01 * m01;
                if (fabs(det) > 1e-30) {
                    bx = (m11 * rhs0 - m01 * rhs1) / det;
                    by = (m00 * rhs1 - m01 * rhs0) / det;
                } else if (m00 > 1e-30) {
                    bx = rhs0 / m00;
                } else if (m11 > 1e-30) {
                    by = rhs1 / m11;
                }
            }
            ref[0] = bx;
            ref[1] = by;
            ref[2] = cl * bx + cm * by;
            for (int w = 0; w < W; w++) {
                ref[3 + w] = piston[w] - ref[2];
            }
        }
    }

    double trad_y = 0.0;
    double sum_w_sq = 0.0;
    for (int k = 0; k < fo->N_rows; k++) {
        const MeritRowSpec *rs = &fo->rows[k];
        double val = 0.0;
        switch (rs->op) {
            case ROP_INERT:
                val = 0.0; break;
            case ROP_TRAC: case ROP_TRCX: case ROP_TRCY:
            case ROP_ANAC: case ROP_ANCX: case ROP_ANCY: {
                int gi = fo->pfs[rs->pf_idx].ray_start + rs->local_ray;
                if (fo->ray_err[gi] != 0) { fo->has_valid_state = 0; return 0; }
                const double *si = fo->ray_out + (size_t)gi * 14 + 7;
                const double *ref = fo->grp_ref + (size_t)rs->grp_idx * gr_stride;
                int ang = (rs->op >= ROP_ANAC);
                double dx = si[ang ? 3 : 0] - ref[0];
                double dy = si[ang ? 4 : 1] - ref[1];
                if (rs->op == ROP_TRAC || rs->op == ROP_ANAC) val = hypot(dx, dy);
                else if (rs->op == ROP_TRCX || rs->op == ROP_ANCX) val = dx;
                else val = dy;
                break;
            }
            case ROP_TRAR: case ROP_TRAX: case ROP_TRAY:
            case ROP_TRAD: case ROP_ANAR: case ROP_ANAX: case ROP_ANAY: {
                const PFEntry *pf = &fo->pfs[rs->pf_idx];
                int gi = pf->ray_start + rs->local_ray;
                int pc = fo->pfs[pf->primary_pf].ray_start;
                if (fo->ray_err[gi] != 0 || fo->ray_err[pc] != 0) { fo->has_valid_state = 0; return 0; }
                const double *si = fo->ray_out + (size_t)gi * 14 + 7;
                const double *ci = fo->ray_out + (size_t)pc * 14 + 7;
                int ang = (rs->op >= ROP_ANAR);
                double dx = si[ang ? 3 : 0] - ci[ang ? 3 : 0];
                double dy = si[ang ? 4 : 1] - ci[ang ? 4 : 1];
                if (rs->op == ROP_TRAD) { val = dx; trad_y = dy; }
                else if (rs->op == ROP_TRAR || rs->op == ROP_ANAR) val = hypot(dx, dy);
                else if (rs->op == ROP_TRAX || rs->op == ROP_ANAX) val = dx;
                else val = dy;
                break;
            }
            case ROP_TRAE:
                val = trad_y; break;
            case ROP_OPDC: {
                int gi = fo->pfs[rs->pf_idx].ray_start + rs->local_ray;
                if (!fo->ray_opd_ok[gi]) { fo->has_valid_state = 0; return 0; }
                val = fo->ray_opd[gi];
                break;
            }
            case ROP_OPDM: {
                int gi = fo->pfs[rs->pf_idx].ray_start + rs->local_ray;
                if (!fo->ray_opd_ok[gi]) { fo->has_valid_state = 0; return 0; }
                const double *ref = fo->grp_ref + (size_t)rs->grp_idx * gr_stride;
                val = fo->ray_opd[gi] - ref[0];
                break;
            }
            case ROP_OPDX: {
                const PFEntry *pf = &fo->pfs[rs->pf_idx];
                int gi = pf->ray_start + rs->local_ray;
                if (!fo->ray_opd_ok[gi]) { fo->has_valid_state = 0; return 0; }
                const double *si = fo->ray_out + (size_t)gi * 14 + 7;
                const double *ref = fo->grp_ref + (size_t)rs->grp_idx * gr_stride;
                val = fo->ray_opd[gi] - (ref[3 + pf->wave] + ref[0] * si[3] + ref[1] * si[4]);
                break;
            }
            case ROP_EFFL: {
                int w = rs->i2 > 0 ? (rs->i2 - 1) : fo->primary_wave;
                double r_w = r_ep_p;
                if (w != fo->primary_wave) {
                    double d1, d2;
                    compute_pupils_val(fo, w, &d1, &d2, NULL, NULL);
                    r_w = d2;
                }
                val = compute_effl_real(fo, w, r_w);
                break;
            }
            case ROP_WFNO: val = wfno_p; break;
            case ROP_ISFN: {
                double ef_real = compute_effl_real(fo, fo->primary_wave, r_ep_p);
                val = ef_real / (2.0 * r_ep_p);
                break;
            }
            case ROP_TOTR: {
                double zmin = fo->w_vz[0], zmax = fo->w_vz[0];
                for (int m = 1; m < S; m++) {
                    if (fo->w_vz[m] < zmin) zmin = fo->w_vz[m];
                    if (fo->w_vz[m] > zmax) zmax = fo->w_vz[m];
                }
                val = zmax - zmin;
                break;
            }
            case ROP_TTHI: {
                double tot = 0.0;
                for (int m = rs->i1; m <= rs->i2; m++) tot += fo->w_thick[m];
                val = tot;
                break;
            }
            case ROP_EPDI: val = 2.0 * r_ep_p; break;
            case ROP_ENPP: val = z_ep_p; break;
            case ROP_CTVA: val = fo->w_thick[rs->i1]; break;
            case ROP_CVVA: val = fo->w_P[(size_t)rs->i1 * ROW_WIDTH + COL_CY]; break;
            case ROP_COVA: val = fo->w_P[(size_t)rs->i1 * ROW_WIDTH + COL_KY]; break;
            case ROP_PMVA: val = fo->w_P[(size_t)rs->i1 * ROW_WIDTH + COL_EVEN + rs->i2 - 1]; break;
            case ROP_RWCE: case ROP_RWCH: {
                const GrpEntry *ge = &fo->grps[rs->grp_idx];
                const double *ref = fo->grp_ref + (size_t)rs->grp_idx * gr_stride;
                double sw = 0.0, swr2 = 0.0;
                for (int m = 0; m < ge->mem_count; m++) {
                    const GrpMember *gm = &fo->mems[ge->mem_start + m];
                    int gi = fo->pfs[gm->pf_idx].ray_start + gm->local_ray;
                    if (!fo->ray_opd_ok[gi]) continue;
                    double res;
                    if (rs->op == ROP_RWCE) {
                        const double *si = fo->ray_out + (size_t)gi * 14 + 7;
                        res = fo->ray_opd[gi] - (ref[3 + gm->wave] + ref[0] * si[3] + ref[1] * si[4]);
                    } else {
                        res = fo->ray_opd[gi] - ref[3 + gm->wave];
                    }
                    sw += gm->weight;
                    swr2 += gm->weight * res * res;
                }
                if (sw <= 0.0) { fo->has_valid_state = 0; return 0; }
                val = sqrt(swr2 / sw);
                break;
            }
            case ROP_BOUND_CENTER:
            case ROP_BOUND_EDGE:
            case ROP_BOUND_CURV:
            case ROP_BOUND_CONIC:
            case ROP_BOUND_PARAM:
            case ROP_BOUND_OP: {
                double viol_sum = 0.0;
                for (int bi = rs->g_start; bi < rs->g_start + rs->g_count; bi++) {
                    const BoundSpec *bs = &fo->bounds[bi];
                    double actual = 0.0;
                    if (bs->kind == 0) {
                        actual = fo->w_thick[bs->surf_a];
                    } else if (bs->kind == 1) {
                        double scale = (bs->zone != 0.0) ? (fabs(bs->zone) < 1.0 ? fabs(bs->zone) : 1.0) : 1.0;
                        double ha = edge_effective_height(fo, bs->surf_a, bs->mode, scale, NULL);
                        double hb = edge_effective_height(fo, bs->surf_b, bs->mode, scale, NULL);
                        double za, zb, tmp1, tmp2;
                        sag_eval(fo->w_P + (size_t)bs->surf_a * ROW_WIDTH, 0.0, ha, &za, &tmp1, &tmp2);
                        sag_eval(fo->w_P + (size_t)bs->surf_b * ROW_WIDTH, 0.0, hb, &zb, &tmp1, &tmp2);
                        if (!isfinite(za) || !isfinite(zb)) { fo->has_valid_state = 0; return 0; }
                        actual = fo->w_thick[bs->surf_a] + zb - za;
                    } else if (bs->kind == 2) {
                        actual = fo->w_P[(size_t)bs->surf_a * ROW_WIDTH + COL_CY];
                    } else if (bs->kind == 3) {
                        actual = fo->w_P[(size_t)bs->surf_a * ROW_WIDTH + COL_KY];
                    } else if (bs->kind == 4) {
                        actual = fo->w_P[(size_t)bs->surf_a * ROW_WIDTH + COL_EVEN + bs->param - 1];
                    } else if (bs->kind == 5) {
                        actual = fo->row_vals[bs->surf_a];
                    }
                    double g_val = (bs->dir > 0) ? (actual - bs->target) : (bs->target - actual);
                    out_g[bi] = g_val;
                    double diff = actual - bs->target;
                    if (bs->dir > 0 && diff < 0.0) viol_sum += diff;
                    else if (bs->dir < 0 && diff > 0.0) viol_sum += diff;
                }
                val = rs->target + viol_sum;
                break;
            }
            default:
                fo->has_valid_state = 0;
                return 0;
        }
        if (!isfinite(val)) { fo->has_valid_state = 0; return 0; }
        fo->row_vals[k] = val;
        if (out_vals) out_vals[k] = val;
        if (rs->weight > 0.0) {
            double d = val - rs->target;
            sum_w_sq += rs->weight * d * d;
            if (rs->r_idx >= 0) {
                out_r[rs->r_idx] = rs->sqrt_w * d;
            }
        }
    }

    for (int bi = 0; bi < fo->N_g; bi++) {
        const BoundSpec *bs = &fo->bounds[bi];
        if (bs->kind == 6) {
            out_g[bi] = x[bs->surf_a] - bs->target;
        } else if (bs->kind == 7) {
            out_g[bi] = bs->target - x[bs->surf_a];
        }
    }

    *out_merit = (fo->total_weight > 0.0) ? sqrt(sum_w_sq / fo->total_weight) : 0.0;
    memcpy(fo->last_x, x, (size_t)fo->V * sizeof(double));
    fo->has_valid_state = 1;
    return 1;
}

typedef struct {
    FastOpt *fo;
    SysView sv_w[32];
    TanView tan_w[32];
    double z_ep;
    double r_ep;
    double z0;
    const double *dz_ep;
    const double *dr_ep;
    const int *hi_k;
} JacRayCtx;

static void jac_rays_chunk(void *vctx, size_t start, size_t end) {
    const JacRayCtx *c = (const JacRayCtx *)vctx;
    FastOpt *fo = c->fo;
    const int S = fo->S, V = fo->V;
    double sx_s[64], sy_s[64], sz_s[64], z0_s[64];
    double *sx = sx_s, *sy = sy_s, *sz = sz_s, *zarr = z0_s;
    double *hbuf = NULL;
    if (V > 64) {
        hbuf = (double *)malloc((size_t)V * 4 * sizeof(double));
        sx = hbuf; sy = sx + V; sz = sy + V; zarr = sz + V;
    }
    memset(zarr, 0, (size_t)V * sizeof(double));
    int fin_z = isfinite(c->z_ep);
    for (int j = 0; j < V; j++) sz[j] = fin_z ? c->dz_ep[j] : 0.0;

    for (size_t gi = start; gi < end; gi++) {
        int w = fo->ray_wave[gi];
        double px = fo->b_px[gi], py = fo->b_py[gi];
        for (int j = 0; j < V; j++) {
            sx[j] = c->dr_ep[j] * px;
            sy[j] = c->dr_ep[j] * py;
        }
        int64_t err, vig;
        walk_coaxial_ad(&c->sv_w[w], &c->tan_w[w], S - 1,
                        c->r_ep * px, c->r_ep * py, c->z0,
                        fo->b_dir[gi * 3], fo->b_dir[gi * 3 + 1], fo->b_dir[gi * 3 + 2],
                        sx, sy, sz, zarr, zarr, zarr, zarr, c->hi_k,
                        0, NULL,
                        fo->j_ray_t + (size_t)gi * 2 * V * TANGENT_WIDTH,
                        &err, &vig);
    }
    if (hbuf) free(hbuf);
}

static int fast_opt_jac_core(FastOpt *fo, const double *x, double *out_J, double *out_G) {
    const int S = fo->S, W = fo->W, V = fo->V;
    int need_eval = !fo->has_valid_state;
    if (!need_eval) {
        for (int j = 0; j < V; j++) {
            if (fo->last_x[j] != x[j]) { need_eval = 1; break; }
        }
    }
    if (need_eval) {
        double tmp_merit;
        double r_stack[512], g_stack[512];
        double *tr = (fo->N_r <= 512) ? r_stack : (double *)malloc((size_t)(fo->N_r + 1) * sizeof(double));
        double *tg = (fo->N_g <= 512) ? g_stack : (double *)malloc((size_t)(fo->N_g + 1) * sizeof(double));
        int ok = fast_opt_eval_core(fo, x, tr, tg, NULL, &tmp_merit);
        if (fo->N_r > 512) free(tr);
        if (fo->N_g > 512) free(tg);
        if (!ok) return 0;
    }

    double *d_cv = fo->j_d_cv;
    double *d_th = fo->j_d_th;
    double *d_vz = fo->j_d_vz;
    double *d_na = fo->j_d_na;
    double *d_semi = fo->j_d_semi;
    double *d_mech = fo->j_d_mech;
    double *d_row_vals = fo->j_d_row_vals;
    double *d_curv_cell = fo->j_d_curv_cell;
    double *d_conic_cell = fo->j_d_conic_cell;
    double *d_par_cell = fo->j_d_par_cell;

    memset(d_cv, 0, (size_t)S * V * sizeof(double));
    memset(d_th, 0, (size_t)S * V * sizeof(double));
    memset(d_vz, 0, (size_t)S * V * sizeof(double));
    memset(d_na, 0, (size_t)W * S * V * sizeof(double));
    memset(d_semi, 0, (size_t)S * V * sizeof(double));
    memset(d_mech, 0, (size_t)S * V * sizeof(double));
    memset(d_row_vals, 0, (size_t)fo->N_rows * V * sizeof(double));
    memset(d_curv_cell, 0, (size_t)S * V * sizeof(double));
    memset(d_conic_cell, 0, (size_t)S * V * sizeof(double));
    memset(d_par_cell, 0, (size_t)S * 8 * V * sizeof(double));

    for (int j = 0; j < V; j++) {
        int k = fo->vars[j].surf;
        int kind = fo->vars[j].kind;
        if (kind == V_CURV) {
            d_curv_cell[(size_t)k * V + j] = 1.0;
            d_cv[(size_t)k * V + j] += 1.0;
        } else if (kind == V_THICK) {
            d_th[(size_t)k * V + j] = 1.0;
        } else if (kind == V_CONIC) {
            d_conic_cell[(size_t)k * V + j] = 1.0;
        } else if (kind == V_PAR) {
            int p = fo->vars[j].param;
            d_par_cell[((size_t)k * 8 + (p - 1)) * V + j] = 1.0;
            if (p == 1) d_cv[(size_t)k * V + j] += 2.0;
        } else if (kind == V_SEMI) {
            d_semi[(size_t)k * V + j] = 1.0;
        } else if (kind == V_ND || kind == V_VD) {
            double nd = fo->w_nd[k], vd = fo->w_vd[k], dpgf = fo->base_dpgf[k];
            for (int w = 0; w < W; w++) {
                double dnd, dvd;
                model_disp_deriv(fo->wave_um[w], nd, vd, dpgf, &dnd, &dvd);
                double dn = (kind == V_ND) ? dnd : dvd;
                d_na[((size_t)w * S + k) * V + j] = fo->sign[k] * dn;
                for (int m = k + 1; m < S; m++) {
                    if (!fo->mirror[m]) break;
                    d_na[((size_t)w * S + m) * V + j] = fo->sign[m] * dn;
                }
            }
        }
    }

    double p_hy1[256], p_ua1[256], p_hy2[256], p_ua2[256];
    double p_dhy1_s[256 * 64], p_dua1_s[256 * 64], p_dhy2_s[256 * 64], p_dua2_s[256 * 64];
    int big_p = (S * V > 256 * 64);
    double *p_dhy1 = big_p ? (double *)malloc((size_t)S * V * sizeof(double)) : p_dhy1_s;
    double *p_dua1 = big_p ? (double *)malloc((size_t)S * V * sizeof(double)) : p_dua1_s;
    double *p_dhy2 = big_p ? (double *)malloc((size_t)S * V * sizeof(double)) : p_dhy2_s;
    double *p_dua2 = big_p ? (double *)malloc((size_t)S * V * sizeof(double)) : p_dua2_s;

    for (int si = 0; si < fo->N_solves; si++) {
        const SolveSpec *sv = &fo->solves[si];
        int k = sv->surf;
        if (sv->kind == SOLVE_PICKUP) {
            int r = sv->ref_surf;
            const double *src_d = (sv->ref_col == 0) ? (d_curv_cell + (size_t)r * V)
                                : (sv->ref_col == 1) ? (d_th + (size_t)r * V)
                                : (sv->ref_col == 2) ? (d_conic_cell + (size_t)r * V)
                                : (d_par_cell + ((size_t)r * 8 + sv->param - 1) * V);
            for (int j = 0; j < V; j++) {
                double dv = sv->scale * src_d[j];
                if (sv->col == 0) {
                    d_cv[(size_t)k * V + j] += dv - d_curv_cell[(size_t)k * V + j];
                    d_curv_cell[(size_t)k * V + j] = dv;
                } else if (sv->col == 1) {
                    d_th[(size_t)k * V + j] = dv;
                } else if (sv->col == 2) {
                    d_conic_cell[(size_t)k * V + j] = dv;
                } else {
                    if (sv->param == 1) d_cv[(size_t)k * V + j] += 2.0 * (dv - d_par_cell[((size_t)k * 8) * V + j]);
                    d_par_cell[((size_t)k * 8 + sv->param - 1) * V + j] = dv;
                }
            }
        } else if (sv->kind == SOLVE_COMP) {
            for (int j = 0; j < V; j++) d_th[(size_t)k * V + j] = -d_th[(size_t)sv->ref_surf * V + j];
        } else if (sv->kind == SOLVE_POS) {
            int lo = sv->ref_surf <= k ? sv->ref_surf : k + 1;
            int hi = sv->ref_surf <= k ? k : sv->ref_surf;
            for (int j = 0; j < V; j++) {
                double s0 = 0.0;
                for (int m = lo; m < hi; m++) s0 += d_th[(size_t)m * V + j];
                d_th[(size_t)k * V + j] = -s0;
            }
        } else if (sv->kind == SOLVE_MRH) {
            int pw = fo->primary_wave;
            paraxial_trace_dual(S, V, fo->w_P, fo->w_thick, fo->w_nafter + (size_t)pw * S, fo->n0[pw],
                                d_cv, d_th, d_na + (size_t)pw * S * V, 1.0, 0.0, p_hy1, p_ua1, p_dhy1, p_dua1);
            double h = p_hy1[k], u = p_ua1[k];
            for (int j = 0; j < V; j++) {
                if (sv->value == 0.0) {
                    d_th[(size_t)k * V + j] = -(p_dhy1[(size_t)k * V + j] * u - h * p_dua1[(size_t)k * V + j]) / (u * u);
                } else {
                    double hm = fo->cached_r_ep_p * h, um = fo->cached_r_ep_p * u;
                    double dhm = fo->cached_r_ep_p * p_dhy1[(size_t)k * V + j];
                    double dum = fo->cached_r_ep_p * p_dua1[(size_t)k * V + j];
                    d_th[(size_t)k * V + j] = (-dhm * um - (sv->value - hm) * dum) / (um * um);
                }
            }
        }
    }

    for (int k = 1; k < S; k++) {
        for (int j = 0; j < V; j++) {
            d_vz[(size_t)k * V + j] = d_vz[(size_t)(k - 1) * V + j] + d_th[(size_t)(k - 1) * V + j];
        }
    }

    double dz_ep_p[256], dr_ep_p[256], dz_xp_p[256];
    double deffl_w[32 * 256];
    memset(dz_ep_p, 0, (size_t)V * sizeof(double));
    memset(dr_ep_p, 0, (size_t)V * sizeof(double));
    memset(dz_xp_p, 0, (size_t)V * sizeof(double));

    for (int w = 0; w < W; w++) {
        const double *na = fo->w_nafter + (size_t)w * S;
        const double *dna = d_na + (size_t)w * S * V;
        paraxial_trace_dual(S, V, fo->w_P, fo->w_thick, na, fo->n0[w], d_cv, d_th, dna, 1.0, 0.0, p_hy1, p_ua1, p_dhy1, p_dua1);
        double u_img = p_ua1[S - 2];
        double n_img = fabs(na[S - 2]);
        double sg_img = na[S - 2] >= 0.0 ? 1.0 : -1.0;
        const double *du_img = p_dua1 + (size_t)(S - 2) * V;
        const double *dn_img = dna + (size_t)(S - 2) * V;
        for (int j = 0; j < V; j++) {
            double d_nabs = sg_img * dn_img[j];
            deffl_w[w * 256 + j] = (d_nabs * u_img + n_img * du_img[j]) / (n_img * n_img * u_img * u_img);
        }
        if (w == fo->primary_wave) {
            paraxial_trace_dual(S, V, fo->w_P, fo->w_thick, na, fo->n0[w], d_cv, d_th, dna, 0.0, 1.0, p_hy2, p_ua2, p_dhy2, p_dua2);
            int st = fo->stop_idx;
            double A = p_hy1[st], B = p_hy2[st];
            const double *dA = p_dhy1 + (size_t)st * V;
            const double *dB = p_dhy2 + (size_t)st * V;
            for (int j = 0; j < V; j++) {
                dz_ep_p[j] = (fabs(A) > 1e-12) ? ((dB[j] * A - B * dA[j]) / (A * A)) : 0.0;
            }
            if (fo->ap_type == AP_FNO) {
                double denom = 2.0 * fo->ap_value * n_img * fabs(u_img);
                double su = u_img >= 0.0 ? 1.0 : -1.0;
                for (int j = 0; j < V; j++) {
                    double d_nabs = sg_img * dn_img[j];
                    double d_uabs = su * du_img[j];
                    dr_ep_p[j] = -2.0 * fo->ap_value * (d_nabs * fabs(u_img) + n_img * d_uabs) / (denom * denom);
                }
            } else if (fo->ap_type == AP_FLOA) {
                double sa = A >= 0.0 ? 1.0 : -1.0;
                double stop_semi = fo->w_semi[st];
                for (int j = 0; j < V; j++) {
                    double ds = d_semi[(size_t)st * V + j];
                    dr_ep_p[j] = (ds * fabs(A) - stop_semi * sa * dA[j]) / (A * A);
                }
            }
        }
    }

    int64_t *l_ptr = fo->j_l_ptr;
    int64_t *l_var = fo->j_l_var;
    int64_t *l_col = fo->j_l_col;
    double *l_mult = fo->j_l_mult;
    int64_t *slot_all = fo->j_slot_all;
    int64_t *slot_ep = fo->j_slot_ep;
    double *ray_t = fo->j_ray_t;

    double z_ep_p = fo->cached_z_ep_p;
    double r_ep_p = fo->cached_r_ep_p;
    double z0 = isfinite(z_ep_p) ? z_ep_p : 0.0;
    int fin_z = isfinite(z_ep_p);

    double T_stack[64 * TANGENT_WIDTH], scr_stack[64 * 6], out_stack[256 * 7];
    double *T_buf = (V <= 64) ? T_stack : (double *)malloc((size_t)V * TANGENT_WIDTH * sizeof(double));
    double *scr_buf = (V <= 64) ? scr_stack : (double *)malloc((size_t)V * 6 * sizeof(double));
    double *tmp_ray_out = (S <= 256) ? out_stack : (double *)malloc((size_t)S * 7 * sizeof(double));
    double *tmp_rim_t = fo->needs_auto_semi ? (double *)malloc((size_t)S * V * TANGENT_WIDTH * sizeof(double)) : NULL;

    int bw_copy[256];
    if (fo->needs_auto_semi) memcpy(bw_copy, fo->bind_wave, (size_t)S * sizeof(int));

    int hi_k[256];
    int cur_hi = 0;
    for (int j = 0; j < V; j++) {
        if (dr_ep_p[j] != 0.0 || (fin_z && dz_ep_p[j] != 0.0)) cur_hi = j + 1;
    }
    for (int k = 0; k < S; k++) {
        for (int j = cur_hi; j < V; j++) {
            int act = (d_vz[(size_t)k * V + j] != 0.0 ||
                       d_curv_cell[(size_t)k * V + j] != 0.0 ||
                       d_conic_cell[(size_t)k * V + j] != 0.0);
            if (!act) {
                for (int e = 0; e < 8; e++) {
                    if (d_par_cell[((size_t)k * 8 + e) * V + j] != 0.0) { act = 1; break; }
                }
            }
            if (!act) {
                for (int w = 0; w < W; w++) {
                    if (d_na[((size_t)w * S + k) * V + j] != 0.0 ||
                        (k > 0 && d_na[((size_t)w * S + k - 1) * V + j] != 0.0)) { act = 1; break; }
                }
            }
            if (act) cur_hi = j + 1;
        }
        hi_k[k] = cur_hi;
    }

    JacRayCtx jctx;
    jctx.fo = fo;
    jctx.z_ep = z_ep_p;
    jctx.r_ep = r_ep_p;
    jctx.z0 = z0;
    jctx.dz_ep = dz_ep_p;
    jctx.dr_ep = dr_ep_p;
    jctx.hi_k = (S <= 256) ? hi_k : NULL;

    for (int w = 0; w < W; w++) {
        int64_t *lw_ptr = l_ptr + (size_t)w * (S + 1);
        int64_t *lw_var = l_var + (size_t)w * fo->j_max_links;
        int64_t *lw_col = l_col + (size_t)w * fo->j_max_links;
        double *lw_mult = l_mult + (size_t)w * fo->j_max_links;
        int nlinks = 0;
        for (int k = 0; k < S; k++) {
            lw_ptr[k] = nlinks;
            for (int j = 0; j < V; j++) {
                double dc = d_curv_cell[(size_t)k * V + j];
                if (dc != 0.0) {
                    lw_var[nlinks] = j; lw_col[nlinks] = COL_CX; lw_mult[nlinks] = dc; nlinks++;
                    lw_var[nlinks] = j; lw_col[nlinks] = COL_CY; lw_mult[nlinks] = dc; nlinks++;
                }
                double dk = d_conic_cell[(size_t)k * V + j];
                if (dk != 0.0) {
                    lw_var[nlinks] = j; lw_col[nlinks] = COL_KX; lw_mult[nlinks] = dk; nlinks++;
                    lw_var[nlinks] = j; lw_col[nlinks] = COL_KY; lw_mult[nlinks] = dk; nlinks++;
                }
                for (int e = 0; e < 8; e++) {
                    double dp = d_par_cell[((size_t)k * 8 + e) * V + j];
                    if (dp != 0.0) {
                        lw_var[nlinks] = j; lw_col[nlinks] = COL_EVEN + e; lw_mult[nlinks] = dp; nlinks++;
                    }
                }
                if (k > 0) {
                    double dn1 = d_na[((size_t)w * S + k - 1) * V + j];
                    if (dn1 != 0.0) {
                        lw_var[nlinks] = j; lw_col[nlinks] = INDEX_BEFORE; lw_mult[nlinks] = dn1; nlinks++;
                    }
                }
                double dn2 = d_na[((size_t)w * S + k) * V + j];
                if (dn2 != 0.0) {
                    lw_var[nlinks] = j; lw_col[nlinks] = INDEX_AFTER; lw_mult[nlinks] = dn2; nlinks++;
                }
            }
        }
        lw_ptr[S] = nlinks;

        SysView sv = {S, S - 1, 0, 0, fo->mode, fo->w_P, fo->w_AP, fo->w_vz,
                      fo->w_nafter + (size_t)w * S, fo->mirror, fo->sign, fo->index,
                      NULL, NULL, fo->n0[w], fo->wave_mm[w]};
        jctx.sv_w[w] = sv;
        TanView tep = {V, nlinks > 0, d_vz, lw_ptr, lw_var, lw_col, lw_mult, slot_ep, 2};
        jctx.tan_w[w] = tep;

        {
            double r_w = r_ep_p;
            double dr_w[256];
            if (w == fo->primary_wave) {
                memcpy(dr_w, dr_ep_p, (size_t)V * sizeof(double));
            } else {
                double d1, d2;
                compute_pupils_val(fo, w, &d1, &d2, NULL, NULL);
                r_w = d2;
                memset(dr_w, 0, (size_t)V * sizeof(double));
            }
            double epd_w = 2.0 * r_w;
            int has_epd = isfinite(epd_w) && epd_w > 0.0;
            double h_pb = 1e-4 * (has_epd ? epd_w : 1.0);
            double zarr_s[64], sy_s[64], pb_t_s[64 * TANGENT_WIDTH];
            double *zarr = (V <= 64) ? zarr_s : (double *)calloc((size_t)V, sizeof(double));
            double *sy_pb = (V <= 64) ? sy_s : (double *)malloc((size_t)V * sizeof(double));
            double *pb_t = (V <= 64) ? pb_t_s : (double *)malloc((size_t)V * TANGENT_WIDTH * sizeof(double));
            if (V <= 64) memset(zarr_s, 0, (size_t)V * sizeof(double));
            for (int j = 0; j < V; j++) sy_pb[j] = has_epd ? (2e-4 * dr_w[j]) : 0.0;
            int64_t slot_pb[256];
            for (int k = 0; k < S; k++) slot_pb[k] = (k == S - 2) ? 0 : -1;
            TanView tpb = {V, nlinks > 0, d_vz, lw_ptr, lw_var, lw_col, lw_mult, slot_pb, 1};
            int64_t err_pb = 0, vig_pb = 0;
            walk_coaxial_ad(&sv, &tpb, S - 2, 0.0, h_pb, 0.0, 0.0, 0.0, 1.0,
                            zarr, sy_pb, zarr, zarr, zarr, zarr, zarr, jctx.hi_k,
                            1, tmp_ray_out, pb_t, &err_pb, &vig_pb);
            if (err_pb == 0 && S >= 2) {
                const double *sp = tmp_ray_out + (size_t)(S - 2) * 7;
                double m = sp[4], n = sp[5];
                double na_prev = fo->w_nafter[(size_t)w * S + S - 2];
                double n_img = fabs(na_prev);
                double sg_ni = na_prev >= 0.0 ? 1.0 : -1.0;
                double sg_n = n >= 0.0 ? 1.0 : -1.0;
                if (fabs(m) > 1e-30 && fabs(n) > 1e-30 && n_img > 1e-30) {
                    double ef = -h_pb * fabs(n) * fo->sign[S - 2] / (m * n_img);
                    const double *dn_img = d_na + ((size_t)w * S + S - 2) * V;
                    for (int j = 0; j < V; j++) {
                        const double *tj = pb_t + (size_t)j * TANGENT_WIDTH;
                        double d_nabs = sg_n * tj[5];
                        double d_ni = sg_ni * dn_img[j];
                        deffl_w[w * 256 + j] = ef * (sy_pb[j] / h_pb + d_nabs / fabs(n) - tj[4] / m - d_ni / n_img);
                    }
                }
            }
            if (V > 64) { free(pb_t); free(sy_pb); free(zarr); }
        }

        if (w == fo->primary_wave && fo->any_opd && isfinite(fo->cached_z_xp_p)) {
            double sl = tan(fo->cached_xp_height * (M_PI / 180.0));
            double inv = 1.0 / sqrt(sl * sl + 1.0);
            double zarr_s[64], sz_s[64];
            double *zarr = (V <= 64) ? zarr_s : (double *)calloc((size_t)V, sizeof(double));
            double *sz = (V <= 64) ? sz_s : (double *)malloc((size_t)V * sizeof(double));
            if (V <= 64) memset(zarr_s, 0, (size_t)V * sizeof(double));
            for (int j = 0; j < V; j++) sz[j] = fin_z ? dz_ep_p[j] : 0.0;
            double xp_t_s[2 * 64 * TANGENT_WIDTH];
            double *xp_t = (V <= 64) ? xp_t_s : (double *)malloc((size_t)2 * V * TANGENT_WIDTH * sizeof(double));
            int64_t err, vig;
            walk_coaxial_ad(&sv, &tep, S - 1, 0.0, 0.0, z0, 0.0, sl * inv, inv,
                            zarr, zarr, sz, zarr, zarr, zarr, zarr, jctx.hi_k,
                            1, tmp_ray_out, xp_t, &err, &vig);
            const double *si = tmp_ray_out + (size_t)(S - 1) * 7;
            const double *ti = xp_t + (size_t)V * TANGENT_WIDTH;
            double y_im = si[1], m_im = si[4], n_im = si[5];
            if (err == 0 && fabs(m_im) > 1e-15) {
                double inv_m2 = 1.0 / (m_im * m_im);
                for (int j = 0; j < V; j++) {
                    const double *tj = ti + (size_t)j * TANGENT_WIDTH;
                    dz_xp_p[j] = tj[2] - ((tj[1] * n_im + y_im * tj[5]) * m_im - y_im * n_im * tj[4]) * inv_m2;
                }
            }
            if (V > 64) { free(xp_t); free(zarr); free(sz); }
        }

        if (fo->needs_auto_semi) {
            TanView tan_all = {V, nlinks > 0, d_vz, lw_ptr, lw_var, lw_col, lw_mult, slot_all, S};
            double mul = 1.0 + 0.01 * fabs(fo->sdma_percent);
            double sx_s[64], sy_s[64], sz_s[64], z0_s[64];
            double *sx = (V <= 64) ? sx_s : (double *)malloc((size_t)V * sizeof(double));
            double *sy = (V <= 64) ? sy_s : (double *)malloc((size_t)V * sizeof(double));
            double *sz = (V <= 64) ? sz_s : (double *)malloc((size_t)V * sizeof(double));
            double *zarr = (V <= 64) ? z0_s : (double *)calloc((size_t)V, sizeof(double));
            if (V <= 64) memset(z0_s, 0, (size_t)V * sizeof(double));
            for (int j = 0; j < V; j++) sz[j] = fin_z ? dz_ep_p[j] : 0.0;
            for (int k = 0; k < S; k++) {
                if (fo->semi_fixed[k] || bw_copy[k] != w || fo->bind_ray[k] < 0) continue;
                int r = fo->bind_ray[k];
                double sc = fo->bind_scale[k];
                double px = sc * fo->rim_px[r], py = sc * fo->rim_py[r];
                for (int j = 0; j < V; j++) {
                    sx[j] = dr_ep_p[j] * px;
                    sy[j] = dr_ep_p[j] * py;
                }
                int64_t err, vig;
                walk_coaxial_ad(&sv, &tan_all, S - 1,
                                r_ep_p * px, r_ep_p * py, z0,
                                fo->rim_dir[r * 3], fo->rim_dir[r * 3 + 1], fo->rim_dir[r * 3 + 2],
                                sx, sy, sz, zarr, zarr, zarr, zarr, jctx.hi_k,
                                1, tmp_ray_out, tmp_rim_t, &err, &vig);
                for (int m = k; m < S; m++) {
                    if (fo->semi_fixed[m] || bw_copy[m] != w || fo->bind_ray[m] != r || fo->bind_scale[m] != sc) continue;
                    double rx = tmp_ray_out[m * 7], ry = tmp_ray_out[m * 7 + 1];
                    double rad = hypot(rx, ry);
                    double fac = (m == fo->stop_idx || m == S - 1) ? 1.0 : mul;
                    if (rad > 1e-15) {
                        const double *tm = tmp_rim_t + (size_t)m * V * TANGENT_WIDTH;
                        for (int j = 0; j < V; j++) {
                            double drad = (rx * tm[(size_t)j * TANGENT_WIDTH] + ry * tm[(size_t)j * TANGENT_WIDTH + 1]) / rad;
                            d_semi[(size_t)m * V + j] = drad * fac;
                            if (!fo->mech_fixed[m]) d_mech[(size_t)m * V + j] = drad * fac;
                        }
                    }
                    bw_copy[m] = -2;
                }
            }
            if (V > 64) { free(sx); free(sy); free(sz); free(zarr); }
        }
    }

    if (fo->total_rays > 0) {
        parallel_for((size_t)fo->total_rays, 12, jac_rays_chunk, &jctx);
    }

    double *d_opd = fo->j_d_opd;
    if (fo->any_opd) {
        memset(d_opd, 0, (size_t)fo->total_rays * V * sizeof(double));
        double d_chief_path[256];
        const double z_xp_p = fo->cached_z_xp_p;
        const double sg_img = fo->sign[S - 1];

        for (int pfi = 0; pfi < fo->N_pf; pfi++) {
            const PFEntry *pf = &fo->pfs[pfi];
            if (!pf->needs_opd) continue;
            const PFEntry *ppf = &fo->pfs[pf->primary_pf];
            int pc = ppf->ray_start;
            if (fo->ray_err[pc] != 0 || !isfinite(z_xp_p)) continue;
            const double *pc_img = fo->ray_out + (size_t)pc * 14 + 7;
            const double *pc_t = ray_t + ((size_t)pc * 2 + 1) * V * TANGENT_WIDTH;
            double Cx = fo->pf_C[pfi * 3], Cy = fo->pf_C[pfi * 3 + 1], Cz = fo->pf_C[pfi * 3 + 2];
            double R = fo->pf_R[pfi], rsign = fo->pf_rsign[pfi];
            double chief_n = sg_img * pc_img[5];
            double ratio_sign = (z_xp_p / chief_n >= 0.0) ? 1.0 : -1.0;

            int w = pf->wave;
            double n0_abs = fabs(fo->n0[w]);
            double n_img_signed = fo->w_nafter[(size_t)w * S + S - 1];
            double n_img = fabs(n_img_signed);
            double sg_nimg = n_img_signed >= 0.0 ? 1.0 : -1.0;
            const double *dn_img = d_na + ((size_t)w * S + S - 1) * V;
            double inv_lam = 1.0 / fo->wave_mm[w];
            double d0x = pf->dir_x, d0y = pf->dir_y, d0z = pf->dir_z;

            for (int r = 0; r < pf->ray_count; r++) {
                int gi = pf->ray_start + r;
                if (!fo->ray_opd_ok[gi]) continue;
                const double *s0 = fo->ray_out + (size_t)gi * 14;
                const double *si = s0 + 7;
                const double *t0 = ray_t + ((size_t)gi * 2) * V * TANGENT_WIDTH;
                const double *ti = ray_t + ((size_t)gi * 2 + 1) * V * TANGENT_WIDTH;
                double dx = sg_img * si[3], dy = sg_img * si[4], dz = sg_img * si[5];
                double rx = si[0] - Cx, ry = si[1] - Cy, rz = si[2] - Cz;
                double bq = -(rx * dx + ry * dy + rz * dz);
                double cq = rx * rx + ry * ry + rz * rz - R * R;
                double disc = bq * bq - cq;
                double s_root = sqrt(disc > 0.0 ? disc : 0.0);
                double s_dist = bq + rsign * s_root;
                double *dop = d_opd + (size_t)gi * V;

                for (int j = 0; j < V; j++) {
                    const double *pcj = pc_t + (size_t)j * TANGENT_WIDTH;
                    double dCx = pcj[0], dCy = pcj[1], dCz = pcj[2];
                    double dcn = sg_img * pcj[5];
                    double dR = ratio_sign * (dz_xp_p[j] * chief_n - z_xp_p * dcn) / (chief_n * chief_n);

                    const double *t0j = t0 + (size_t)j * TANGENT_WIDTH;
                    const double *tij = ti + (size_t)j * TANGENT_WIDTH;
                    double d_inc = n0_abs * (t0j[0] * d0x + t0j[1] * d0y + (t0j[2] + d_vz[j]) * d0z);
                    double d_opl = tij[6] + d_inc;
                    double ddx = sg_img * tij[3], ddy = sg_img * tij[4], ddz = sg_img * tij[5];
                    double drx = tij[0] - dCx, dry = tij[1] - dCy, drz = tij[2] - dCz;
                    double d_bq = -(drx * dx + dry * dy + drz * dz + rx * ddx + ry * ddy + rz * ddz);
                    double d_cq = 2.0 * (rx * drx + ry * dry + rz * drz - R * dR);
                    double d_s = d_bq + ((s_root > 1e-15) ? (rsign * (bq * d_bq - 0.5 * d_cq) / s_root) : 0.0);
                    double d_path = -(d_opl + sg_nimg * dn_img[j] * s_dist + n_img * d_s);
                    if (r == 0) d_chief_path[j] = d_path;
                    dop[j] = (d_path - d_chief_path[j]) * inv_lam;
                }
            }
        }
    }

    const int gr_stride = W + 3;
    double *d_grp_ref = fo->j_d_grp_ref;
    if (fo->N_grp > 0) memset(d_grp_ref, 0, (size_t)fo->N_grp * gr_stride * V * sizeof(double));
    for (int g = 0; g < fo->N_grp; g++) {
        const GrpEntry *ge = &fo->grps[g];
        const double *ref = fo->grp_ref + (size_t)g * gr_stride;
        double *dref = d_grp_ref + (size_t)g * gr_stride * V;
        double sum_w = 0.0;
        int valid_cnt = 0;
        for (int m = 0; m < ge->mem_count; m++) {
            const GrpMember *gm = &fo->mems[ge->mem_start + m];
            int gi = fo->pfs[gm->pf_idx].ray_start + gm->local_ray;
            int okm = (ge->kind >= 2) ? (fo->ray_opd_ok[gi] != 0) : (fo->ray_err[gi] == 0);
            if (okm) { sum_w += gm->weight; valid_cnt++; }
        }
        int use_ones = (sum_w <= 0.0);
        if (use_ones) sum_w = (double)valid_cnt;

        if (ge->kind == 0 || ge->kind == 1) {
            int col_x = (ge->kind == 0) ? 0 : 3;
            int col_y = (ge->kind == 0) ? 1 : 4;
            for (int m = 0; m < ge->mem_count; m++) {
                const GrpMember *gm = &fo->mems[ge->mem_start + m];
                int gi = fo->pfs[gm->pf_idx].ray_start + gm->local_ray;
                if (fo->ray_err[gi] != 0) continue;
                double wt = (use_ones ? 1.0 : gm->weight) / sum_w;
                const double *ti = ray_t + ((size_t)gi * 2 + 1) * V * TANGENT_WIDTH;
                for (int j = 0; j < V; j++) {
                    if (!ge->mirrored) dref[0 * V + j] += wt * ti[(size_t)j * TANGENT_WIDTH + col_x];
                    if (!(ge->mirrored && ge->axial)) dref[1 * V + j] += wt * ti[(size_t)j * TANGENT_WIDTH + col_y];
                }
            }
        } else if (ge->kind == 2) {
            for (int m = 0; m < ge->mem_count; m++) {
                const GrpMember *gm = &fo->mems[ge->mem_start + m];
                int gi = fo->pfs[gm->pf_idx].ray_start + gm->local_ray;
                if (!fo->ray_opd_ok[gi]) continue;
                double wt = (use_ones ? 1.0 : gm->weight) / sum_w;
                const double *dop = d_opd + (size_t)gi * V;
                for (int j = 0; j < V; j++) dref[0 * V + j] += wt * dop[j];
            }
        } else if (ge->kind == 4) {
            double wp_w[32];
            int wp_cnt[32];
            for (int w = 0; w < W; w++) { wp_w[w] = 0.0; wp_cnt[w] = 0; }
            for (int m = 0; m < ge->mem_count; m++) {
                const GrpMember *gm = &fo->mems[ge->mem_start + m];
                int gi = fo->pfs[gm->pf_idx].ray_start + gm->local_ray;
                if (!fo->ray_opd_ok[gi]) continue;
                double wt = use_ones ? 1.0 : gm->weight;
                wp_w[gm->wave] += wt; wp_cnt[gm->wave]++;
            }
            for (int j = 0; j < V; j++) {
                double d_pis[32];
                for (int w = 0; w < W; w++) d_pis[w] = 0.0;
                for (int m = 0; m < ge->mem_count; m++) {
                    const GrpMember *gm = &fo->mems[ge->mem_start + m];
                    int gi = fo->pfs[gm->pf_idx].ray_start + gm->local_ray;
                    if (!fo->ray_opd_ok[gi]) continue;
                    double wt = use_ones ? 1.0 : gm->weight;
                    int w = gm->wave;
                    if (wp_w[w] > 0.0) d_pis[w] += (wt / wp_w[w]) * d_opd[(size_t)gi * V + j];
                    else if (wp_cnt[w] > 0) d_pis[w] += d_opd[(size_t)gi * V + j] / (double)wp_cnt[w];
                }
                for (int w = 0; w < W; w++) dref[(3 + w) * V + j] = d_pis[w];
            }
        } else {
            double wp_w[32], piston[32];
            int wp_cnt[32];
            for (int w = 0; w < W; w++) { wp_w[w] = 0.0; wp_cnt[w] = 0; piston[w] = ref[3 + w] + ref[2]; }
            double cl = 0.0, cm = 0.0;
            for (int m = 0; m < ge->mem_count; m++) {
                const GrpMember *gm = &fo->mems[ge->mem_start + m];
                int gi = fo->pfs[gm->pf_idx].ray_start + gm->local_ray;
                if (!fo->ray_opd_ok[gi]) continue;
                double wt = use_ones ? 1.0 : gm->weight;
                wp_w[gm->wave] += wt; wp_cnt[gm->wave]++;
                const double *si = fo->ray_out + (size_t)gi * 14 + 7;
                cl += wt * si[3]; cm += wt * si[4];
            }
            cl /= sum_w; cm /= sum_w;
            double m00 = 0.0, m01 = 0.0, m11 = 0.0;
            for (int m = 0; m < ge->mem_count; m++) {
                const GrpMember *gm = &fo->mems[ge->mem_start + m];
                int gi = fo->pfs[gm->pf_idx].ray_start + gm->local_ray;
                if (!fo->ray_opd_ok[gi]) continue;
                double wt = use_ones ? 1.0 : gm->weight;
                const double *si = fo->ray_out + (size_t)gi * 14 + 7;
                double dl = ge->mirrored ? 0.0 : (si[3] - cl);
                double dm = (ge->mirrored && ge->axial) ? 0.0 : (si[4] - cm);
                m00 += wt * dl * dl; m01 += wt * dl * dm; m11 += wt * dm * dm;
            }
            double bx = ref[0], by = ref[1];
            double det = m00 * m11 - m01 * m01;

            for (int j = 0; j < V; j++) {
                double d_pis[32];
                for (int w = 0; w < W; w++) d_pis[w] = 0.0;
                double dcl = 0.0, dcm = 0.0;
                for (int m = 0; m < ge->mem_count; m++) {
                    const GrpMember *gm = &fo->mems[ge->mem_start + m];
                    int gi = fo->pfs[gm->pf_idx].ray_start + gm->local_ray;
                    if (!fo->ray_opd_ok[gi]) continue;
                    double wt = use_ones ? 1.0 : gm->weight;
                    int w = gm->wave;
                    if (wp_w[w] > 0.0) d_pis[w] += (wt / wp_w[w]) * d_opd[(size_t)gi * V + j];
                    else if (wp_cnt[w] > 0) d_pis[w] += d_opd[(size_t)gi * V + j] / (double)wp_cnt[w];
                    const double *ti = ray_t + ((size_t)gi * 2 + 1) * V * TANGENT_WIDTH;
                    dcl += (wt / sum_w) * ti[(size_t)j * TANGENT_WIDTH + 3];
                    dcm += (wt / sum_w) * ti[(size_t)j * TANGENT_WIDTH + 4];
                }
                double dm00 = 0.0, dm01 = 0.0, dm11 = 0.0, dr0 = 0.0, dr1 = 0.0;
                for (int m = 0; m < ge->mem_count; m++) {
                    const GrpMember *gm = &fo->mems[ge->mem_start + m];
                    int gi = fo->pfs[gm->pf_idx].ray_start + gm->local_ray;
                    if (!fo->ray_opd_ok[gi]) continue;
                    double wt = use_ones ? 1.0 : gm->weight;
                    const double *si = fo->ray_out + (size_t)gi * 14 + 7;
                    const double *ti = ray_t + ((size_t)gi * 2 + 1) * V * TANGENT_WIDTH;
                    double dl = ge->mirrored ? 0.0 : (si[3] - cl);
                    double dm = (ge->mirrored && ge->axial) ? 0.0 : (si[4] - cm);
                    double ddl = ge->mirrored ? 0.0 : (ti[(size_t)j * TANGENT_WIDTH + 3] - dcl);
                    double ddm = (ge->mirrored && ge->axial) ? 0.0 : (ti[(size_t)j * TANGENT_WIDTH + 4] - dcm);
                    double op = fo->ray_opd[gi] - piston[gm->wave];
                    double dop = d_opd[(size_t)gi * V + j] - d_pis[gm->wave];
                    dm00 += 2.0 * wt * dl * ddl;
                    dm01 += wt * (ddl * dm + dl * ddm);
                    dm11 += 2.0 * wt * dm * ddm;
                    dr0 += wt * (ddl * op + dl * dop);
                    dr1 += wt * (ddm * op + dm * dop);
                }
                double r0 = dr0 - (dm00 * bx + dm01 * by);
                double r1 = dr1 - (dm01 * bx + dm11 * by);
                double dbx = 0.0, dby = 0.0;
                if (ge->mirrored && ge->axial) {
                    dbx = 0.0; dby = 0.0;
                } else if (ge->mirrored) {
                    dbx = 0.0; dby = (m11 > 1e-30) ? (r1 / m11) : 0.0;
                } else if (fabs(det) > 1e-30) {
                    dbx = (m11 * r0 - m01 * r1) / det;
                    dby = (m00 * r1 - m01 * r0) / det;
                } else if (m00 > 1e-30) {
                    dbx = r0 / m00;
                } else if (m11 > 1e-30) {
                    dby = r1 / m11;
                }
                dref[0 * V + j] = dbx;
                dref[1 * V + j] = dby;
                double dshift = dcl * bx + cl * dbx + dcm * by + cm * dby;
                for (int w = 0; w < W; w++) {
                    dref[(3 + w) * V + j] = d_pis[w] - dshift;
                }
            }
        }
    }

    double d_trad_y[256];
    memset(d_trad_y, 0, (size_t)V * sizeof(double));
    for (int k = 0; k < fo->N_rows; k++) {
        const MeritRowSpec *rs = &fo->rows[k];
        double *dr = d_row_vals + (size_t)k * V;
        switch (rs->op) {
            case ROP_TRAC: case ROP_TRCX: case ROP_TRCY:
            case ROP_ANAC: case ROP_ANCX: case ROP_ANCY: {
                int gi = fo->pfs[rs->pf_idx].ray_start + rs->local_ray;
                const double *si = fo->ray_out + (size_t)gi * 14 + 7;
                const double *ti = ray_t + ((size_t)gi * 2 + 1) * V * TANGENT_WIDTH;
                const double *ref = fo->grp_ref + (size_t)rs->grp_idx * gr_stride;
                const double *dref = d_grp_ref + (size_t)rs->grp_idx * gr_stride * V;
                int ang = (rs->op >= ROP_ANAC);
                int cx_c = ang ? 3 : 0, cy_c = ang ? 4 : 1;
                double dx = si[cx_c] - ref[0], dy = si[cy_c] - ref[1];
                double rad = hypot(dx, dy);
                for (int j = 0; j < V; j++) {
                    double ddx = ti[(size_t)j * TANGENT_WIDTH + cx_c] - dref[0 * V + j];
                    double ddy = ti[(size_t)j * TANGENT_WIDTH + cy_c] - dref[1 * V + j];
                    if (rs->op == ROP_TRAC || rs->op == ROP_ANAC) dr[j] = (rad > 1e-15) ? ((dx * ddx + dy * ddy) / rad) : 0.0;
                    else if (rs->op == ROP_TRCX || rs->op == ROP_ANCX) dr[j] = ddx;
                    else dr[j] = ddy;
                }
                break;
            }
            case ROP_TRAR: case ROP_TRAX: case ROP_TRAY:
            case ROP_TRAD: case ROP_ANAR: case ROP_ANAX: case ROP_ANAY: {
                const PFEntry *pf = &fo->pfs[rs->pf_idx];
                int gi = pf->ray_start + rs->local_ray;
                int pc = fo->pfs[pf->primary_pf].ray_start;
                const double *si = fo->ray_out + (size_t)gi * 14 + 7;
                const double *ci = fo->ray_out + (size_t)pc * 14 + 7;
                const double *ti = ray_t + ((size_t)gi * 2 + 1) * V * TANGENT_WIDTH;
                const double *tc = ray_t + ((size_t)pc * 2 + 1) * V * TANGENT_WIDTH;
                int ang = (rs->op >= ROP_ANAR);
                int cx_c = ang ? 3 : 0, cy_c = ang ? 4 : 1;
                double dx = si[cx_c] - ci[cx_c], dy = si[cy_c] - ci[cy_c];
                double rad = hypot(dx, dy);
                for (int j = 0; j < V; j++) {
                    double ddx = ti[(size_t)j * TANGENT_WIDTH + cx_c] - tc[(size_t)j * TANGENT_WIDTH + cx_c];
                    double ddy = ti[(size_t)j * TANGENT_WIDTH + cy_c] - tc[(size_t)j * TANGENT_WIDTH + cy_c];
                    if (rs->op == ROP_TRAD) { dr[j] = ddx; d_trad_y[j] = ddy; }
                    else if (rs->op == ROP_TRAR || rs->op == ROP_ANAR) dr[j] = (rad > 1e-15) ? ((dx * ddx + dy * ddy) / rad) : 0.0;
                    else if (rs->op == ROP_TRAX || rs->op == ROP_ANAX) dr[j] = ddx;
                    else dr[j] = ddy;
                }
                break;
            }
            case ROP_TRAE:
                memcpy(dr, d_trad_y, (size_t)V * sizeof(double));
                break;
            case ROP_OPDC: {
                int gi = fo->pfs[rs->pf_idx].ray_start + rs->local_ray;
                memcpy(dr, d_opd + (size_t)gi * V, (size_t)V * sizeof(double));
                break;
            }
            case ROP_OPDM: {
                int gi = fo->pfs[rs->pf_idx].ray_start + rs->local_ray;
                const double *dref = d_grp_ref + (size_t)rs->grp_idx * gr_stride * V;
                for (int j = 0; j < V; j++) dr[j] = d_opd[(size_t)gi * V + j] - dref[0 * V + j];
                break;
            }
            case ROP_OPDX: {
                const PFEntry *pf = &fo->pfs[rs->pf_idx];
                int gi = pf->ray_start + rs->local_ray;
                const double *si = fo->ray_out + (size_t)gi * 14 + 7;
                const double *ti = ray_t + ((size_t)gi * 2 + 1) * V * TANGENT_WIDTH;
                const double *ref = fo->grp_ref + (size_t)rs->grp_idx * gr_stride;
                const double *dref = d_grp_ref + (size_t)rs->grp_idx * gr_stride * V;
                for (int j = 0; j < V; j++) {
                    dr[j] = d_opd[(size_t)gi * V + j]
                          - (dref[(3 + pf->wave) * V + j]
                             + dref[0 * V + j] * si[3] + ref[0] * ti[(size_t)j * TANGENT_WIDTH + 3]
                             + dref[1 * V + j] * si[4] + ref[1] * ti[(size_t)j * TANGENT_WIDTH + 4]);
                }
                break;
            }
            case ROP_EFFL: {
                int w = rs->i2 > 0 ? (rs->i2 - 1) : fo->primary_wave;
                memcpy(dr, deffl_w + w * 256, (size_t)V * sizeof(double));
                break;
            }
            case ROP_ISFN: {
                double ef = compute_effl_real(fo, fo->primary_wave, r_ep_p);
                double epd = 2.0 * r_ep_p;
                const double *def = deffl_w + fo->primary_wave * 256;
                for (int j = 0; j < V; j++) {
                    dr[j] = (def[j] * epd - ef * 2.0 * dr_ep_p[j]) / (epd * epd);
                }
                break;
            }
            case ROP_TOTR: {
                int imin = 0, imax = 0;
                for (int m = 1; m < S; m++) {
                    if (fo->w_vz[m] < fo->w_vz[imin]) imin = m;
                    if (fo->w_vz[m] > fo->w_vz[imax]) imax = m;
                }
                for (int j = 0; j < V; j++) dr[j] = d_vz[(size_t)imax * V + j] - d_vz[(size_t)imin * V + j];
                break;
            }
            case ROP_TTHI:
                for (int m = rs->i1; m <= rs->i2; m++)
                    for (int j = 0; j < V; j++) dr[j] += d_th[(size_t)m * V + j];
                break;
            case ROP_EPDI:
                for (int j = 0; j < V; j++) dr[j] = 2.0 * dr_ep_p[j];
                break;
            case ROP_ENPP:
                memcpy(dr, dz_ep_p, (size_t)V * sizeof(double));
                break;
            case ROP_CTVA:
                memcpy(dr, d_th + (size_t)rs->i1 * V, (size_t)V * sizeof(double));
                break;
            case ROP_CVVA:
                memcpy(dr, d_curv_cell + (size_t)rs->i1 * V, (size_t)V * sizeof(double));
                break;
            case ROP_COVA:
                memcpy(dr, d_conic_cell + (size_t)rs->i1 * V, (size_t)V * sizeof(double));
                break;
            case ROP_PMVA:
                memcpy(dr, d_par_cell + ((size_t)rs->i1 * 8 + rs->i2 - 1) * V, (size_t)V * sizeof(double));
                break;
            case ROP_RWCE: case ROP_RWCH: {
                const GrpEntry *ge = &fo->grps[rs->grp_idx];
                const double *ref = fo->grp_ref + (size_t)rs->grp_idx * gr_stride;
                const double *dref = d_grp_ref + (size_t)rs->grp_idx * gr_stride * V;
                double rms_val = fo->row_vals[k];
                double sw = 0.0;
                for (int m = 0; m < ge->mem_count; m++) {
                    const GrpMember *gm = &fo->mems[ge->mem_start + m];
                    int gi = fo->pfs[gm->pf_idx].ray_start + gm->local_ray;
                    if (fo->ray_opd_ok[gi]) sw += gm->weight;
                }
                if (sw > 0.0 && rms_val > 1e-15) {
                    for (int m = 0; m < ge->mem_count; m++) {
                        const GrpMember *gm = &fo->mems[ge->mem_start + m];
                        int gi = fo->pfs[gm->pf_idx].ray_start + gm->local_ray;
                        if (!fo->ray_opd_ok[gi]) continue;
                        const double *si = fo->ray_out + (size_t)gi * 14 + 7;
                        const double *ti = ray_t + ((size_t)gi * 2 + 1) * V * TANGENT_WIDTH;
                        double res;
                        if (rs->op == ROP_RWCE) {
                            res = fo->ray_opd[gi] - (ref[3 + gm->wave] + ref[0] * si[3] + ref[1] * si[4]);
                        } else {
                            res = fo->ray_opd[gi] - ref[3 + gm->wave];
                        }
                        double fac = gm->weight * res / (sw * rms_val);
                        for (int j = 0; j < V; j++) {
                            double dres;
                            if (rs->op == ROP_RWCE) {
                                dres = d_opd[(size_t)gi * V + j]
                                     - (dref[(3 + gm->wave) * V + j]
                                        + dref[0 * V + j] * si[3] + ref[0] * ti[(size_t)j * TANGENT_WIDTH + 3]
                                        + dref[1 * V + j] * si[4] + ref[1] * ti[(size_t)j * TANGENT_WIDTH + 4]);
                            } else {
                                dres = d_opd[(size_t)gi * V + j] - dref[(3 + gm->wave) * V + j];
                            }
                            dr[j] += fac * dres;
                        }
                    }
                }
                break;
            }
            default:
                break;
        }
        if (rs->r_idx >= 0) {
            double sw = rs->sqrt_w;
            double *Jrow = out_J + (size_t)rs->r_idx * V;
            for (int j = 0; j < V; j++) Jrow[j] = sw * dr[j];
        }
    }

    for (int bi = 0; bi < fo->N_g; bi++) {
        const BoundSpec *bs = &fo->bounds[bi];
        double *Grow = out_G + (size_t)bi * V;
        double sgn = (double)bs->dir;
        if (bs->kind == 0) {
            for (int j = 0; j < V; j++) Grow[j] = sgn * d_th[(size_t)bs->surf_a * V + j];
        } else if (bs->kind == 1) {
            int sa = bs->surf_a, sb = bs->surf_b;
            double scale = (bs->zone != 0.0) ? (fabs(bs->zone) < 1.0 ? fabs(bs->zone) : 1.0) : 1.0;
            int src_a = 0, src_b = 0;
            double ha = edge_effective_height(fo, sa, bs->mode, scale, &src_a);
            double hb = edge_effective_height(fo, sb, bs->mode, scale, &src_b);
            const double *row_a = fo->w_P + (size_t)sa * ROW_WIDTH;
            const double *row_b = fo->w_P + (size_t)sb * ROW_WIDTH;
            double za, zax, zay, zb, zbx, zby;
            sag_eval(row_a, 0.0, ha, &za, &zax, &zay);
            sag_eval(row_b, 0.0, hb, &zb, &zbx, &zby);
            const double *dha = (src_a == 1 ? d_mech : d_semi) + (size_t)sa * V;
            const double *dhb = (src_b == 1 ? d_mech : d_semi) + (size_t)sb * V;
            for (int j = 0; j < V; j++) {
                double d_za = (src_a == 2 ? 0.0 : zay * dha[j] * scale);
                double d_zb = (src_b == 2 ? 0.0 : zby * dhb[j] * scale);
                double dc_a = d_curv_cell[(size_t)sa * V + j];
                if (dc_a != 0.0) {
                    double dz, dzx, dzy;
                    sag_deriv_eval(row_a, COL_CY, 0.0, ha, za, zax, zay, &dz, &dzx, &dzy);
                    d_za += dc_a * dz;
                }
                double dk_a = d_conic_cell[(size_t)sa * V + j];
                if (dk_a != 0.0) {
                    double dz, dzx, dzy;
                    sag_deriv_eval(row_a, COL_KY, 0.0, ha, za, zax, zay, &dz, &dzx, &dzy);
                    d_za += dk_a * dz;
                }
                for (int e = 0; e < 8; e++) {
                    double dp = d_par_cell[((size_t)sa * 8 + e) * V + j];
                    if (dp != 0.0) {
                        double dz, dzx, dzy;
                        sag_deriv_eval(row_a, COL_EVEN + e, 0.0, ha, za, zax, zay, &dz, &dzx, &dzy);
                        d_za += dp * dz;
                    }
                }
                double dc_b = d_curv_cell[(size_t)sb * V + j];
                if (dc_b != 0.0) {
                    double dz, dzx, dzy;
                    sag_deriv_eval(row_b, COL_CY, 0.0, hb, zb, zbx, zby, &dz, &dzx, &dzy);
                    d_zb += dc_b * dz;
                }
                double dk_b = d_conic_cell[(size_t)sb * V + j];
                if (dk_b != 0.0) {
                    double dz, dzx, dzy;
                    sag_deriv_eval(row_b, COL_KY, 0.0, hb, zb, zbx, zby, &dz, &dzx, &dzy);
                    d_zb += dk_b * dz;
                }
                for (int e = 0; e < 8; e++) {
                    double dp = d_par_cell[((size_t)sb * 8 + e) * V + j];
                    if (dp != 0.0) {
                        double dz, dzx, dzy;
                        sag_deriv_eval(row_b, COL_EVEN + e, 0.0, hb, zb, zbx, zby, &dz, &dzx, &dzy);
                        d_zb += dp * dz;
                    }
                }
                Grow[j] = sgn * (d_th[(size_t)sa * V + j] + d_zb - d_za);
            }
        } else if (bs->kind == 2) {
            for (int j = 0; j < V; j++) Grow[j] = sgn * d_curv_cell[(size_t)bs->surf_a * V + j];
        } else if (bs->kind == 3) {
            for (int j = 0; j < V; j++) Grow[j] = sgn * d_conic_cell[(size_t)bs->surf_a * V + j];
        } else if (bs->kind == 4) {
            for (int j = 0; j < V; j++) Grow[j] = sgn * d_par_cell[((size_t)bs->surf_a * 8 + bs->param - 1) * V + j];
        } else if (bs->kind == 5) {
            for (int j = 0; j < V; j++) Grow[j] = sgn * d_row_vals[(size_t)bs->surf_a * V + j];
        } else if (bs->kind == 6) {
            memset(Grow, 0, (size_t)V * sizeof(double));
            Grow[bs->surf_a] = 1.0;
        } else if (bs->kind == 7) {
            memset(Grow, 0, (size_t)V * sizeof(double));
            Grow[bs->surf_a] = -1.0;
        }
    }

    if (V > 64) { free(T_buf); free(scr_buf); }
    if (S > 256) free(tmp_ray_out);
    free(tmp_rim_t);
    if (big_p) { free(p_dhy1); free(p_dua1); free(p_dhy2); free(p_dua2); }
    return 1;
}

static void *dup_buf(PyObject *arr_obj, size_t nbytes) {
    void *p = malloc(nbytes ? nbytes : 8);
    if (p && nbytes) memcpy(p, PyArray_DATA((PyArrayObject *)arr_obj), nbytes);
    return p;
}

static PyObject *py_fast_opt_create(PyObject *self, PyObject *args) {
    PyObject *d;
    if (!PyArg_ParseTuple(args, "O!", &PyDict_Type, &d)) return NULL;

    FastOpt *fo = (FastOpt *)calloc(1, sizeof(FastOpt));
    if (!fo) return PyErr_NoMemory();

#define GET_INT(k) (int)PyLong_AsLong(PyDict_GetItemString(d, k))
#define GET_DBL(k) PyFloat_AsDouble(PyDict_GetItemString(d, k))
#define GET_ARR(k) PyDict_GetItemString(d, k)

    fo->S = GET_INT("S");
    fo->W = GET_INT("W");
    fo->F = GET_INT("F");
    fo->V = GET_INT("V");
    fo->N_solves = GET_INT("N_solves");
    fo->primary_wave = GET_INT("primary_wave");
    fo->stop_idx = GET_INT("stop_idx");
    fo->ap_type = GET_INT("ap_type");
    fo->ap_value = GET_DBL("ap_value");
    fo->field_sx = GET_DBL("field_sx");
    fo->field_sy = GET_DBL("field_sy");
    fo->field_max = GET_DBL("field_max");
    fo->sdma_percent = GET_DBL("sdma_percent");
    fo->sdma_margin = GET_DBL("sdma_margin");
    fo->needs_auto_semi = GET_INT("needs_auto_semi");
    fo->total_weight = GET_DBL("total_weight");

    int S = fo->S, W = fo->W, V = fo->V;
    fo->wave_um = (double *)dup_buf(GET_ARR("wave_um"), (size_t)W * sizeof(double));
    fo->wave_mm = (double *)dup_buf(GET_ARR("wave_mm"), (size_t)W * sizeof(double));
    fo->wave_weight = (double *)dup_buf(GET_ARR("wave_weight"), (size_t)W * sizeof(double));
    fo->n0 = (double *)dup_buf(GET_ARR("n0"), (size_t)W * sizeof(double));

    fo->mode = (int64_t *)dup_buf(GET_ARR("mode"), (size_t)S * sizeof(int64_t));
    fo->base_P = (double *)dup_buf(GET_ARR("base_P"), (size_t)S * ROW_WIDTH * sizeof(double));
    fo->base_AP = (double *)dup_buf(GET_ARR("base_AP"), (size_t)S * 7 * sizeof(double));
    fo->base_thick = (double *)dup_buf(GET_ARR("base_thick"), (size_t)S * sizeof(double));
    fo->base_semi = (double *)dup_buf(GET_ARR("base_semi"), (size_t)S * sizeof(double));
    fo->base_mech = (double *)dup_buf(GET_ARR("base_mech"), (size_t)S * sizeof(double));
    fo->semi_fixed = (uint8_t *)dup_buf(GET_ARR("semi_fixed"), (size_t)S);
    fo->mech_fixed = (uint8_t *)dup_buf(GET_ARR("mech_fixed"), (size_t)S);
    fo->mirror = (uint8_t *)dup_buf(GET_ARR("mirror"), (size_t)S);
    fo->sign = (double *)dup_buf(GET_ARR("sign"), (size_t)S * sizeof(double));
    fo->index = (int64_t *)dup_buf(GET_ARR("index"), (size_t)S * sizeof(int64_t));
    fo->base_nafter = (double *)dup_buf(GET_ARR("base_nafter"), (size_t)W * S * sizeof(double));
    fo->is_model = (uint8_t *)dup_buf(GET_ARR("is_model"), (size_t)S);
    fo->base_nd = (double *)dup_buf(GET_ARR("base_nd"), (size_t)S * sizeof(double));
    fo->base_vd = (double *)dup_buf(GET_ARR("base_vd"), (size_t)S * sizeof(double));
    fo->base_dpgf = (double *)dup_buf(GET_ARR("base_dpgf"), (size_t)S * sizeof(double));

    fo->vars = (VarSpec *)malloc((size_t)(V + 1) * sizeof(VarSpec));
    const int64_t *v_i = (const int64_t *)PyArray_DATA((PyArrayObject *)GET_ARR("vars_i"));
    for (int j = 0; j < V; j++) {
        fo->vars[j].surf = (int)v_i[j * 3];
        fo->vars[j].kind = (int)v_i[j * 3 + 1];
        fo->vars[j].param = (int)v_i[j * 3 + 2];
    }

    fo->solves = (SolveSpec *)malloc((size_t)(fo->N_solves + 1) * sizeof(SolveSpec));
    if (fo->N_solves > 0) {
        const int64_t *sv_i = (const int64_t *)PyArray_DATA((PyArrayObject *)GET_ARR("solves_i"));
        const double *sv_f = (const double *)PyArray_DATA((PyArrayObject *)GET_ARR("solves_f"));
        for (int i = 0; i < fo->N_solves; i++) {
            fo->solves[i].surf = (int)sv_i[i * 6 + 0];
            fo->solves[i].kind = (int)sv_i[i * 6 + 1];
            fo->solves[i].col = (int)sv_i[i * 6 + 2];
            fo->solves[i].param = (int)sv_i[i * 6 + 3];
            fo->solves[i].ref_surf = (int)sv_i[i * 6 + 4];
            fo->solves[i].ref_col = (int)sv_i[i * 6 + 5];
            fo->solves[i].value = sv_f[i * 3 + 0];
            fo->solves[i].scale = sv_f[i * 3 + 1];
            fo->solves[i].offset = sv_f[i * 3 + 2];
        }
    }

    fo->rim_n = GET_INT("rim_n");
    fo->rim_hx = (double *)dup_buf(GET_ARR("rim_hx"), (size_t)fo->rim_n * sizeof(double));
    fo->rim_hy = (double *)dup_buf(GET_ARR("rim_hy"), (size_t)fo->rim_n * sizeof(double));
    fo->rim_px = (double *)dup_buf(GET_ARR("rim_px"), (size_t)fo->rim_n * sizeof(double));
    fo->rim_py = (double *)dup_buf(GET_ARR("rim_py"), (size_t)fo->rim_n * sizeof(double));
    fo->rim_dir = (double *)dup_buf(GET_ARR("rim_dir"), (size_t)fo->rim_n * 3 * sizeof(double));

    fo->batch_n = (int *)malloc((size_t)W * sizeof(int));
    fo->batch_offset = (int *)malloc((size_t)(W + 1) * sizeof(int));
    const int64_t *bn = (const int64_t *)PyArray_DATA((PyArrayObject *)GET_ARR("batch_n"));
    int tot = 0;
    for (int w = 0; w < W; w++) {
        fo->batch_offset[w] = tot;
        fo->batch_n[w] = (int)bn[w];
        tot += (int)bn[w];
    }
    fo->batch_offset[W] = tot;
    fo->total_rays = tot;
    fo->ray_wave = (int *)malloc((size_t)(tot + 1) * sizeof(int));
    for (int w = 0; w < W; w++) {
        for (int i = fo->batch_offset[w]; i < fo->batch_offset[w + 1]; i++) fo->ray_wave[i] = w;
    }
    fo->b_px = (double *)dup_buf(GET_ARR("b_px"), (size_t)tot * sizeof(double));
    fo->b_py = (double *)dup_buf(GET_ARR("b_py"), (size_t)tot * sizeof(double));
    fo->b_hx = (double *)dup_buf(GET_ARR("b_hx"), (size_t)tot * sizeof(double));
    fo->b_hy = (double *)dup_buf(GET_ARR("b_hy"), (size_t)tot * sizeof(double));
    fo->b_dir = (double *)dup_buf(GET_ARR("b_dir"), (size_t)tot * 3 * sizeof(double));

    fo->N_pf = GET_INT("N_pf");
    fo->pfs = (PFEntry *)malloc((size_t)(fo->N_pf + 1) * sizeof(PFEntry));
    const int64_t *pf_i = (const int64_t *)PyArray_DATA((PyArrayObject *)GET_ARR("pf_i"));
    const double *pf_f = (const double *)PyArray_DATA((PyArrayObject *)GET_ARR("pf_f"));
    fo->any_opd = 0;
    for (int i = 0; i < fo->N_pf; i++) {
        fo->pfs[i].wave = (int)pf_i[i * 5 + 0];
        fo->pfs[i].ray_start = (int)pf_i[i * 5 + 1];
        fo->pfs[i].ray_count = (int)pf_i[i * 5 + 2];
        fo->pfs[i].primary_pf = (int)pf_i[i * 5 + 3];
        fo->pfs[i].needs_opd = (int)pf_i[i * 5 + 4];
        if (fo->pfs[i].needs_opd) fo->any_opd = 1;
        fo->pfs[i].hx = pf_f[i * 7 + 0];
        fo->pfs[i].hy = pf_f[i * 7 + 1];
        fo->pfs[i].fx = pf_f[i * 7 + 2];
        fo->pfs[i].fy = pf_f[i * 7 + 3];
        fo->pfs[i].dir_x = pf_f[i * 7 + 4];
        fo->pfs[i].dir_y = pf_f[i * 7 + 5];
        fo->pfs[i].dir_z = pf_f[i * 7 + 6];
    }

    fo->N_grp = GET_INT("N_grp");
    fo->grps = (GrpEntry *)malloc((size_t)(fo->N_grp + 1) * sizeof(GrpEntry));
    if (fo->N_grp > 0) {
        const int64_t *gi = (const int64_t *)PyArray_DATA((PyArrayObject *)GET_ARR("grp_i"));
        for (int i = 0; i < fo->N_grp; i++) {
            fo->grps[i].kind = (int)gi[i * 5 + 0];
            fo->grps[i].mirrored = (int)gi[i * 5 + 1];
            fo->grps[i].axial = (int)gi[i * 5 + 2];
            fo->grps[i].mem_start = (int)gi[i * 5 + 3];
            fo->grps[i].mem_count = (int)gi[i * 5 + 4];
        }
    }
    fo->N_mem = GET_INT("N_mem");
    fo->mems = (GrpMember *)malloc((size_t)(fo->N_mem + 1) * sizeof(GrpMember));
    if (fo->N_mem > 0) {
        const int64_t *mi = (const int64_t *)PyArray_DATA((PyArrayObject *)GET_ARR("mem_i"));
        const double *mf = (const double *)PyArray_DATA((PyArrayObject *)GET_ARR("mem_f"));
        for (int i = 0; i < fo->N_mem; i++) {
            fo->mems[i].pf_idx = (int)mi[i * 3 + 0];
            fo->mems[i].local_ray = (int)mi[i * 3 + 1];
            fo->mems[i].wave = (int)mi[i * 3 + 2];
            fo->mems[i].weight = mf[i];
        }
    }

    fo->N_rows = GET_INT("N_rows");
    fo->N_r = GET_INT("N_r");
    fo->N_g = GET_INT("N_g");
    fo->rows = (MeritRowSpec *)malloc((size_t)(fo->N_rows + 1) * sizeof(MeritRowSpec));
    const int64_t *ri = (const int64_t *)PyArray_DATA((PyArrayObject *)GET_ARR("rows_i"));
    const double *rf = (const double *)PyArray_DATA((PyArrayObject *)GET_ARR("rows_f"));
    for (int i = 0; i < fo->N_rows; i++) {
        fo->rows[i].op = (int)ri[i * 11 + 0];
        fo->rows[i].i1 = (int)ri[i * 11 + 1];
        fo->rows[i].i2 = (int)ri[i * 11 + 2];
        fo->rows[i].pf_idx = (int)ri[i * 11 + 3];
        fo->rows[i].local_ray = (int)ri[i * 11 + 4];
        fo->rows[i].grp_idx = (int)ri[i * 11 + 5];
        fo->rows[i].dir = (int)ri[i * 11 + 6];
        fo->rows[i].mode = (int)ri[i * 11 + 7];
        fo->rows[i].r_idx = (int)ri[i * 11 + 8];
        fo->rows[i].g_start = (int)ri[i * 11 + 9];
        fo->rows[i].g_count = (int)ri[i * 11 + 10];
        fo->rows[i].target = rf[i * 3 + 0];
        fo->rows[i].weight = rf[i * 3 + 1];
        fo->rows[i].sqrt_w = sqrt(rf[i * 3 + 1] > 0.0 ? rf[i * 3 + 1] : 0.0);
        fo->rows[i].zone = rf[i * 3 + 2];
    }

    fo->bounds = (BoundSpec *)malloc((size_t)(fo->N_g + 1) * sizeof(BoundSpec));
    if (fo->N_g > 0) {
        const int64_t *bi = (const int64_t *)PyArray_DATA((PyArrayObject *)GET_ARR("bounds_i"));
        const double *bf = (const double *)PyArray_DATA((PyArrayObject *)GET_ARR("bounds_f"));
        for (int i = 0; i < fo->N_g; i++) {
            fo->bounds[i].row_idx = (int)bi[i * 7 + 0];
            fo->bounds[i].surf_a = (int)bi[i * 7 + 1];
            fo->bounds[i].surf_b = (int)bi[i * 7 + 2];
            fo->bounds[i].kind = (int)bi[i * 7 + 3];
            fo->bounds[i].param = (int)bi[i * 7 + 4];
            fo->bounds[i].dir = (int)bi[i * 7 + 5];
            fo->bounds[i].mode = (int)bi[i * 7 + 6];
            fo->bounds[i].target = bf[i * 3 + 0];
            fo->bounds[i].scale = bf[i * 3 + 1];
            fo->bounds[i].zone = bf[i * 3 + 2];
        }
    }

    fo->w_P = (double *)malloc((size_t)S * ROW_WIDTH * sizeof(double));
    fo->w_AP = (double *)malloc((size_t)S * 7 * sizeof(double));
    fo->w_thick = (double *)malloc((size_t)S * sizeof(double));
    fo->w_vz = (double *)malloc((size_t)S * sizeof(double));
    fo->w_semi = (double *)malloc((size_t)S * sizeof(double));
    fo->w_mech = (double *)malloc((size_t)S * sizeof(double));
    fo->w_nafter = (double *)malloc((size_t)W * S * sizeof(double));
    fo->w_nd = (double *)malloc((size_t)S * sizeof(double));
    fo->w_vd = (double *)malloc((size_t)S * sizeof(double));
    fo->bind_wave = (int *)malloc((size_t)S * sizeof(int));
    fo->bind_ray = (int *)malloc((size_t)S * sizeof(int));
    fo->bind_scale = (double *)malloc((size_t)S * sizeof(double));
    fo->ray_out = (double *)malloc((size_t)(tot + 1) * 14 * sizeof(double));
    fo->ray_err = (int64_t *)malloc((size_t)(tot + 1) * sizeof(int64_t));
    fo->ray_vig = (int64_t *)malloc((size_t)(tot + 1) * sizeof(int64_t));
    fo->ray_opd = (double *)malloc((size_t)(tot + 1) * sizeof(double));
    fo->ray_opd_ok = (uint8_t *)malloc((size_t)(tot + 1));
    fo->pf_C = (double *)malloc((size_t)(fo->N_pf + 1) * 3 * sizeof(double));
    fo->pf_R = (double *)malloc((size_t)(fo->N_pf + 1) * sizeof(double));
    fo->pf_rsign = (double *)malloc((size_t)(fo->N_pf + 1) * sizeof(double));
    fo->pf_chief_path = (double *)malloc((size_t)(fo->N_pf + 1) * sizeof(double));
    fo->grp_ref = (double *)malloc((size_t)(fo->N_grp + 1) * (size_t)(W + 3) * sizeof(double));
    fo->row_vals = (double *)malloc((size_t)(fo->N_rows + 1) * sizeof(double));
    fo->last_x = (double *)malloc((size_t)(V + 1) * sizeof(double));

    fo->j_d_cv = (double *)malloc((size_t)S * V * sizeof(double));
    fo->j_d_th = (double *)malloc((size_t)S * V * sizeof(double));
    fo->j_d_vz = (double *)malloc((size_t)S * V * sizeof(double));
    fo->j_d_na = (double *)malloc((size_t)W * S * V * sizeof(double));
    fo->j_d_semi = (double *)malloc((size_t)S * V * sizeof(double));
    fo->j_d_mech = (double *)malloc((size_t)S * V * sizeof(double));
    fo->j_d_row_vals = (double *)malloc((size_t)(fo->N_rows + 1) * V * sizeof(double));
    fo->j_d_curv_cell = (double *)malloc((size_t)S * V * sizeof(double));
    fo->j_d_conic_cell = (double *)malloc((size_t)S * V * sizeof(double));
    fo->j_d_par_cell = (double *)malloc((size_t)S * 8 * V * sizeof(double));
    fo->j_max_links = V * 4 + fo->N_solves * V * 2 + S * V * 4 + 32;
    fo->j_l_ptr = (int64_t *)malloc((size_t)W * (S + 1) * sizeof(int64_t));
    fo->j_l_var = (int64_t *)malloc((size_t)W * fo->j_max_links * sizeof(int64_t));
    fo->j_l_col = (int64_t *)malloc((size_t)W * fo->j_max_links * sizeof(int64_t));
    fo->j_l_mult = (double *)malloc((size_t)W * fo->j_max_links * sizeof(double));
    fo->j_slot_all = (int64_t *)malloc((size_t)S * sizeof(int64_t));
    fo->j_slot_ep = (int64_t *)malloc((size_t)S * sizeof(int64_t));
    for (int k = 0; k < S; k++) { fo->j_slot_all[k] = k; fo->j_slot_ep[k] = -1; }
    fo->j_slot_ep[0] = 0; fo->j_slot_ep[S - 1] = 1;
    fo->j_ray_t = (double *)malloc((size_t)(tot + 1) * 2 * V * TANGENT_WIDTH * sizeof(double));
    fo->j_d_opd = (double *)malloc((size_t)(tot + 1) * V * sizeof(double));
    fo->j_d_grp_ref = (double *)malloc((size_t)(fo->N_grp + 1) * (size_t)(W + 3) * V * sizeof(double));

#undef GET_INT
#undef GET_DBL
#undef GET_ARR

    return PyCapsule_New(fo, "rtc.FastOpt", fast_opt_free);
}

static PyObject *py_fast_opt_measure(PyObject *self, PyObject *args) {
    PyObject *cap, *x_o;
    int want_vals = 0;
    if (!PyArg_ParseTuple(args, "OO|i", &cap, &x_o, &want_vals)) return NULL;
    FastOpt *fo = (FastOpt *)PyCapsule_GetPointer(cap, "rtc.FastOpt");
    if (!fo) return NULL;
    const double *x = (const double *)PyArray_DATA((PyArrayObject *)x_o);

    npy_intp rdim[1] = {fo->N_r};
    npy_intp gdim[1] = {fo->N_g};
    PyArrayObject *r_a = (PyArrayObject *)PyArray_EMPTY(1, rdim, NPY_FLOAT64, 0);
    PyArrayObject *g_a = (PyArrayObject *)PyArray_EMPTY(1, gdim, NPY_FLOAT64, 0);
    PyArrayObject *v_a = NULL;
    if (want_vals) {
        npy_intp vdim[1] = {fo->N_rows};
        v_a = (PyArrayObject *)PyArray_EMPTY(1, vdim, NPY_FLOAT64, 0);
    }
    if (!r_a || !g_a || (want_vals && !v_a)) {
        Py_XDECREF(r_a); Py_XDECREF(g_a); Py_XDECREF(v_a);
        return PyErr_NoMemory();
    }

    double merit = NAN;
    int ok;
    Py_BEGIN_ALLOW_THREADS
    ok = fast_opt_eval_core(fo, x, (double *)PyArray_DATA(r_a), (double *)PyArray_DATA(g_a),
                            v_a ? (double *)PyArray_DATA(v_a) : NULL, &merit);
    Py_END_ALLOW_THREADS

    if (!ok) {
        Py_DECREF(r_a); Py_DECREF(g_a); Py_XDECREF(v_a);
        Py_RETURN_NONE;
    }
    if (want_vals) {
        return Py_BuildValue("(NNdN)", r_a, g_a, merit, v_a);
    }
    return Py_BuildValue("(NNd)", r_a, g_a, merit);
}

static PyObject *py_fast_opt_jacobian(PyObject *self, PyObject *args) {
    PyObject *cap, *x_o;
    if (!PyArg_ParseTuple(args, "OO", &cap, &x_o)) return NULL;
    FastOpt *fo = (FastOpt *)PyCapsule_GetPointer(cap, "rtc.FastOpt");
    if (!fo) return NULL;
    const double *x = (const double *)PyArray_DATA((PyArrayObject *)x_o);

    npy_intp jdims[2] = {fo->N_r, fo->V};
    npy_intp gdims[2] = {fo->N_g, fo->V};
    PyArrayObject *J_a = (PyArrayObject *)PyArray_EMPTY(2, jdims, NPY_FLOAT64, 0);
    PyArrayObject *G_a = (PyArrayObject *)PyArray_EMPTY(2, gdims, NPY_FLOAT64, 0);
    if (!J_a || !G_a) { Py_XDECREF(J_a); Py_XDECREF(G_a); return PyErr_NoMemory(); }

    int ok;
    Py_BEGIN_ALLOW_THREADS
    ok = fast_opt_jac_core(fo, x, (double *)PyArray_DATA(J_a), (double *)PyArray_DATA(G_a));
    Py_END_ALLOW_THREADS

    if (!ok) {
        Py_DECREF(J_a); Py_DECREF(G_a);
        Py_RETURN_NONE;
    }
    return Py_BuildValue("(NN)", J_a, G_a);
}
