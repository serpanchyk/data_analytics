# -*- coding: utf-8 -*-
"""Модель міста для ЛР10 – та сама агентна модель Львова, що в лекції 15 (calc/core.py), без змін у правилах.
Додано лише: параметр custom у City.run (власний захід студента), перетворення координат to_xy і точки старту SEEDS.

  City(mobility).run(K, seed, seed_xy, measures, beta_scale, custom) -> щоденні ряди K прогонів (S, E, I, R, H, …)
  measures: {'school'|'remote'|'masks'|'isolate': (start, dur)}  – заходи з лекції 15
  ASSUME – навчальні припущення моделі (не калібрування під конкретну хворобу).
Дані: дані/lviv_buildings.csv (© OpenStreetMap contributors, ODbL 1.0; знімок 2026-10-13).
"""
import os, io, json, hashlib
import numpy as np, pandas as pd
from scipy.spatial import cKDTree

HERE = os.path.dirname(os.path.abspath(__file__))
DATA = os.path.join(HERE, 'дані') if os.path.isdir(os.path.join(HERE, 'дані')) else HERE
CACHE = os.path.join(DATA, 'кеш_міста'); os.makedirs(CACHE, exist_ok=True)

ASSUME = {
    'n_agents': 12000,
    'roles_share': {'pupil': 0.15, 'student': 0.07, 'worker': 0.50, 'home': 0.28},   # школярі/діти садків, студенти, працівники, вдома
    'household_sizes': [1, 2, 3, 4, 5], 'household_probs': [0.25, 0.30, 0.22, 0.16, 0.07],
    'team_size_work': 12, 'class_size': 25, 'group_size_uni': 30,
    'local_k_work': 40,                  # «місцеві» працівники обирають роботу серед 40 найближчих робочих будівель
    'community_cell_m': 1000,            # вечірні контакти поруч з домом: клітини 1 × 1 км
    'yes_weight': 0.5,                   # будівлі з тегом building=yes: половина ваги і як житло, і як робота
    'lat_days': [2, 3, 4], 'inf_days': [4, 5, 6],        # рівномірно: латентний період у середньому 3 дні, заразний 5 днів
    'beta': {'home': 0.30, 'school': 0.30, 'uni': 0.22, 'work': 0.20, 'community': 0.10, 'transport': 0.10},
    'beta_scale': 1.8,                   # підібрано в c15_city.py так, щоб R0 за поколіннями ≈ 2,5 (див. c_city.json → calib)
    'capacity': 60,                      # умовна місткість лікарень: 60 ліжок на 12 000 агентів (5 на 1 000) – навчальне припущення
    'hosp_prob': 0.04, 'hosp_delay': 3, 'hosp_stay': 10,  # 4 % інфікованих потрапляють у лікарню на 3-й день хвороби, на 10 днів
    'I0': 5, 'T': 240,
    'mask_reduction': 0.3,               # маски: −30 % передачі поза домом
    'remote_share': 0.5,                 # віддалена робота: половина працівників удома
    'detect_prob': 0.3,                  # тестування: щодня 30 % заразних виявляють та ізолюють
    'isolation_home_factor': 0.5,        # ізольований удома заражає родину вдвічі менше
}
ROLE = {'pupil': 0, 'student': 1, 'worker': 2, 'home': 3}


def load_buildings():
    B = pd.read_csv(os.path.join(DATA, 'lviv_buildings.csv'))
    return B


class City:
    """Популяція (фіксована для seed і mobility) + прогони."""
    def __init__(self, mobility=0.25, pop_seed=15, A=ASSUME):
        self.A = A; self.mob = mobility
        key = hashlib.md5(json.dumps([mobility, pop_seed, {k: A[k] for k in ('n_agents', 'roles_share', 'household_sizes', 'household_probs',
                          'team_size_work', 'class_size', 'group_size_uni', 'local_k_work', 'community_cell_m', 'yes_weight')}],
                          sort_keys=True).encode()).hexdigest()[:10]
        p = os.path.join(CACHE, 'city_%s.npz' % key)
        if os.path.exists(p):
            z = np.load(p); self.__dict__.update({k: z[k] for k in z.files})
        else:
            self._build(pop_seed); np.savez_compressed(p, **{k: getattr(self, k) for k in self._keys})
        self.N = len(self.role)
        self.n_hh = int(self.hh.max()) + 1; self.n_day = int(self.dayloc.max()) + 1; self.n_cell = int(self.cell.max()) + 1

    _keys = ['x', 'y', 'home_b', 'hh', 'role', 'dayloc', 'day_b', 'day_kind', 'trav', 'cell', 'bx', 'by']

    def _build(self, seed):
        A = self.A; rng = np.random.default_rng(seed); B = load_buildings(); N = A['n_agents']
        self.bx = B.x_m.values.astype(np.float32); self.by = B.y_m.values.astype(np.float32)
        cap = B.area_m2.values * B.levels.values
        hw = np.where(B.cat == 'home', cap, np.where(B.cat == 'yes', A['yes_weight'] * cap, 0.0))
        ww = np.where(B.cat == 'work', cap, np.where(B.cat == 'yes', A['yes_weight'] * cap, 0.0))
        # домогосподарства: розміри, потім будинок за вагою житла
        sizes = []
        while sum(sizes) < N: sizes.append(int(rng.choice(A['household_sizes'], p=A['household_probs'])))
        sizes[-1] -= sum(sizes) - N
        sizes = [s for s in sizes if s > 0]
        hb = rng.choice(len(B), size=len(sizes), p=hw / hw.sum())
        self.hh = np.repeat(np.arange(len(sizes)), sizes).astype(np.int32)
        self.home_b = np.repeat(hb, sizes).astype(np.int32)
        jit = rng.normal(0, 4, (N, 2))
        self.x = (B.x_m.values[self.home_b] + jit[:, 0]).astype(np.float32); self.y = (B.y_m.values[self.home_b] + jit[:, 1]).astype(np.float32)
        # ролі
        rs = A['roles_share']; names = list(rs)
        self.role = rng.choice([ROLE[k] for k in names], size=N, p=[rs[k] for k in names]).astype(np.int8)
        # місце дня
        day_b = np.full(N, -1, np.int64); kind = np.full(N, -1, np.int8); trav = np.zeros(N, bool)
        sch = np.flatnonzero(B.cat == 'school'); uni = np.flatnonzero(B.cat == 'uni'); wrk = np.flatnonzero(ww > 0)
        ts = cKDTree(np.c_[B.x_m.values[sch], B.y_m.values[sch]]); tw = cKDTree(np.c_[B.x_m.values[wrk], B.y_m.values[wrk]])
        P = np.c_[self.x, self.y]
        i = np.flatnonzero(self.role == 0)                                  # школярі: одна з 3 найближчих шкіл / садків
        _, nn = ts.query(P[i], k=3); day_b[i] = sch[nn[np.arange(len(i)), rng.integers(0, 3, len(i))]]; kind[i] = 0
        i = np.flatnonzero(self.role == 1)                                  # студенти: університет будь-де (за площею)
        uw = (B.area_m2.values * B.levels.values)[uni]; day_b[i] = uni[rng.choice(len(uni), len(i), p=uw / uw.sum())]; kind[i] = 1; trav[i] = True
        i = np.flatnonzero(self.role == 2)                                  # працівники: частка mobility – будь-де, решта – поруч
        far = rng.random(len(i)) < self.mob
        wwn = ww[wrk] / ww[wrk].sum()
        day_b[i[far]] = wrk[rng.choice(len(wrk), far.sum(), p=wwn)]; trav[i[far]] = True
        il = i[~far]; _, nn = tw.query(P[il], k=A['local_k_work'])
        wl = ww[wrk][nn]; wl = wl / wl.sum(1, keepdims=True); u = rng.random(len(il))[:, None]
        pick = (np.cumsum(wl, 1) < u).sum(1); day_b[il] = wrk[nn[np.arange(len(il)), np.minimum(pick, A['local_k_work'] - 1)]]
        kind[i] = 2
        # групи всередині будівлі: класи, групи, команди
        dayloc = np.full(N, -1, np.int64); nxt = 0
        for k, gs in ((0, A['class_size']), (1, A['group_size_uni']), (2, A['team_size_work'])):
            idx = np.flatnonzero(kind == k)
            for b in np.unique(day_b[idx]):
                m = idx[day_b[idx] == b]; m = m[rng.permutation(len(m))]
                ng = int(np.ceil(len(m) / gs)); dayloc[m] = nxt + (np.arange(len(m)) % ng); nxt += ng
        self.dayloc = np.where(dayloc < 0, nxt, dayloc).astype(np.int32)    # «вдома» – фіктивна локація (не використовується)
        self.day_b = day_b.astype(np.int32); self.day_kind = kind; self.trav = trav
        cs = A['community_cell_m']
        cx = np.floor((self.x - self.x.min()) / cs).astype(np.int64); cy = np.floor((self.y - self.y.min()) / cs).astype(np.int64)
        _, self.cell = np.unique(cx * 10000 + cy, return_inverse=True); self.cell = self.cell.astype(np.int32)

    # ------------------------------------------------------------------------------
    def seeds_near(self, px, py, k):
        d = (self.x - px) ** 2 + (self.y - py) ** 2
        return np.argsort(d, kind='stable')[:k]

    def run(self, K=20, seed=0, seed_xy=(0.0, 0.0), measures=None, beta_scale=1.0, T=None, track=False, keep_agents=False,
            contact_scale=1.0, shuffle=False, custom=None):
        """K прогонів одночасно. measures: dict з ключами
             school, remote, masks, isolate: (start, dur) або None;  vacc: (start, dur, rate_per_day) або None;
             contacts: (start, dur, scale) – усі сили зараження × scale (лише для частини II).
           custom: функція custom(day) -> булева маска (N,) тих, хто цього дня НЕ йде на місце дня (школа, ВНЗ, робота), або None.
           Повертає щоденні ряди (K × T+1): S, E, I, R, H (у лікарні), new_inf, new_onset, cost-лічильники.
           track=True (лише K=1): R0 за поколіннями – хто кого заразив.
           shuffle=True: «усі змішуються з тими самими кількостями контактів» – щодня кожен прогін заново роздає людям
           родини, групи дня й клітини (розміри груп і β ті самі, але немає ні простору, ні повторних контактів)."""
        A = self.A; T = T or A['T']; rng = np.random.default_rng(seed); N = self.N; M = measures or {}
        bt = {k: v * beta_scale * A['beta_scale'] * contact_scale for k, v in A['beta'].items()}
        S_, E_, I_, R_ = 0, 1, 2, 3
        st = np.zeros((K, N), np.int8); left = np.zeros((K, N), np.int16)
        hosp_flag = rng.random((K, N)) < A['hosp_prob']
        hleft = np.zeros((K, N), np.int16); hosp_on = np.zeros((K, N), bool); onset = np.full((K, N), -1, np.int16)
        isol = np.zeros((K, N), bool); vacc = np.zeros((K, N), bool)
        vrank = rng.random((K, N)).argsort(1).argsort(1)                     # порядок щеплення в кожному прогоні
        remote = rng.random((K, N)) < A['remote_share']
        e_day = np.full((K, N), 255, np.int16); i_day = np.full((K, N), 255, np.int16); r_day = np.full((K, N), 255, np.int16)
        s0 = self.seeds_near(seed_xy[0], seed_xy[1], A['I0'])
        st[:, s0] = I_; left[:, s0] = rng.choice(A['inf_days'], (K, len(s0))); onset[:, s0] = 0; e_day[:, s0] = 0; i_day[:, s0] = 0
        lat = np.array(A['lat_days']); infd = np.array(A['inf_days'])
        off = np.arange(K)[:, None]
        role = self.role[None, :]; isday = (role != 3); trav = self.trav[None, :]
        out = {k: np.zeros((K, T + 1), np.int32) for k in ('S', 'E', 'I', 'R', 'H', 'new_inf', 'new_onset', 'home_days', 'iso_days', 'doses', 'mask_days')}
        sec = np.zeros(N, np.int32) if track else None; inf_by = np.full(N, -1, np.int32) if track else None
        rng_sh = np.random.default_rng(seed + 10 ** 6); dayi = np.flatnonzero(self.role != 3)
        HH = np.broadcast_to(self.hh[None, :], (K, N)); DL = np.broadcast_to(self.dayloc[None, :], (K, N))
        DK = np.broadcast_to(self.day_kind[None, :], (K, N)); CL = np.broadcast_to(self.cell[None, :], (K, N))
        def win(key, d):
            w = M.get(key); return bool(w) and (w[0] <= d < w[0] + w[1])
        def rec(d):
            out['S'][:, d] = (st == S_).sum(1); out['E'][:, d] = (st == E_).sum(1); out['I'][:, d] = (st == I_).sum(1)
            out['R'][:, d] = (st == R_).sum(1); out['H'][:, d] = (hleft > 0).sum(1)
        rec(0)
        for d in range(1, T + 1):
            sch_c, rem_c, msk, iso_on = win('school', d), win('remote', d), win('masks', d), win('isolate', d)
            # щеплення
            if M.get('vacc') and win('vacc', d):
                st0 = M['vacc'][0]; n_v = int(np.floor(M['vacc'][2] * N * (d - st0 + 1)))
                newv = (vrank < n_v) & ~vacc; vacc |= newv; out['doses'][:, d] = newv.sum(1)
                st[newv & (st == S_)] = R_
            if shuffle:                                                     # щоденне перемішування груп
                HH = self.hh[rng_sh.random((K, N)).argsort(1)]; CL = self.cell[rng_sh.random((K, N)).argsort(1)]
                pd_ = dayi[rng_sh.random((K, len(dayi))).argsort(1)]
                DL = np.broadcast_to(self.dayloc[None, :], (K, N)).copy(); DK = np.broadcast_to(self.day_kind[None, :], (K, N)).copy()
                DL[:, dayi] = self.dayloc[pd_]; DK[:, dayi] = self.day_kind[pd_]
            # хто де вдень
            inf = (st == I_) & ~hosp_on
            if iso_on:
                det = inf & ~isol & (rng.random((K, N)) < A['detect_prob']); isol |= det
            at_day = isday & ~isol & ~hosp_on
            if sch_c: at_day = at_day & (role > 1)
            if rem_c: at_day = at_day & ~((role == 2) & remote)
            if custom is not None:                                          # ВЛАСНИЙ ЗАХІД студента (ЛР10)
                extra = custom(d)
                if extra is not None: at_day = at_day & ~np.broadcast_to(np.asarray(extra, bool), at_day.shape)
            stay_home = isday & ~at_day & ~hosp_on & ~isol
            out['home_days'][:, d] = stay_home.sum(1); out['iso_days'][:, d] = (isol & (st != R_)).sum(1)
            mf = (1 - A['mask_reduction']) if msk else 1.0
            if msk: out['mask_days'][:, d] = (~hosp_on).sum(1)
            # сили зараження
            w_home = np.where(isol, A['isolation_home_factor'], 1.0) * inf
            present = ~hosp_on
            lam = np.zeros((K, N))
            def mix(loc, nloc, who_inf, who_here, beta):
                idx = (off * nloc + loc)
                Iw = np.bincount(idx.ravel(), weights=(who_inf).ravel().astype(float), minlength=K * nloc).reshape(K, nloc)
                Nw = np.bincount(idx.ravel(), weights=who_here.ravel().astype(float), minlength=K * nloc).reshape(K, nloc)
                f = beta * Iw / np.maximum(Nw, 1)
                return np.take_along_axis(f, loc, 1) * who_here, Iw, Nw
            comps = []
            l, _, _ = mix(HH, self.n_hh, w_home, present, bt['home']); comps.append(l)
            bday = np.where(DK == 0, bt['school'], np.where(DK == 1, bt['uni'], bt['work'])).astype(float) * mf
            idx = (off * self.n_day + DL)
            Iw = np.bincount(idx.ravel(), weights=(inf & at_day).ravel().astype(float), minlength=K * self.n_day).reshape(K, self.n_day)
            Nw = np.bincount(idx.ravel(), weights=at_day.ravel().astype(float), minlength=K * self.n_day).reshape(K, self.n_day)
            fday = np.take_along_axis(Iw / np.maximum(Nw, 1), DL, 1) * at_day * bday
            comps.append(fday)
            outdoor = present & ~isol
            l, _, _ = mix(CL, self.n_cell, inf & outdoor, outdoor, bt['community'] * mf); comps.append(l)
            tr_now = trav & at_day
            It = (inf & tr_now).sum(1, keepdims=True); Nt = tr_now.sum(1, keepdims=True)
            comps.append(bt['transport'] * mf * It / np.maximum(Nt, 1) * tr_now)
            lam = sum(comps)
            if win('contacts', d): lam = lam * M['contacts'][2]                # усі контакти × множник (контрфактичне питання)
            newinf = (st == S_) & (rng.random((K, N)) < 1 - np.exp(-lam))
            if track and newinf.any():                                      # хто заразив (K=1)
                for a in np.flatnonzero(newinf[0]):
                    c = np.array([cp[0, a] for cp in comps]); ch = rng.choice(4, p=c / c.sum())
                    if ch == 0: cand = np.flatnonzero((self.hh == self.hh[a]) & inf[0])
                    elif ch == 1: cand = np.flatnonzero((self.dayloc == self.dayloc[a]) & inf[0] & at_day[0])
                    elif ch == 2: cand = np.flatnonzero((self.cell == self.cell[a]) & inf[0] & outdoor[0])
                    else: cand = np.flatnonzero(inf[0] & tr_now[0])
                    if len(cand): src = cand[rng.integers(len(cand))]; sec[src] += 1; inf_by[a] = src
            # переходи станів (спершу ті, хто вже був у E/I)
            left[(st == E_) | (st == I_)] -= 1
            e2i = (st == E_) & (left <= 0); i2r = (st == I_) & (left <= 0)
            st[i2r] = R_; r_day[i2r] = d; isol[i2r] = False
            st[e2i] = I_; left[e2i] = rng.choice(infd, e2i.sum()); onset[e2i] = d; i_day[e2i] = d
            st[newinf] = E_; left[newinf] = rng.choice(lat, newinf.sum()); e_day[newinf] = d
            # лікарня
            hleft[hleft > 0] -= 1; hosp_on &= (st == I_)
            adm = hosp_flag & (onset >= 0) & (d - onset == A['hosp_delay']) & (hleft == 0)
            hleft[adm] = A['hosp_stay']; hosp_on |= adm & (st == I_)
            out['new_inf'][:, d] = newinf.sum(1); out['new_onset'][:, d] = e2i.sum(1)
            rec(d)
        out['new_onset'][:, 0] = len(s0)
        res = {k: v for k, v in out.items()}
        res['ever'] = (e_day < 255).sum(1)                                  # перехворіли (включно з першими I0)
        res['vacc_total'] = vacc.sum(1)
        if keep_agents: res['e_day'], res['i_day'], res['r_day'] = e_day, i_day, r_day
        if track: res['sec'] = sec; res['inf_by'] = inf_by; res['e_day1'] = e_day[0]
        return res




# ---------------------------------------------------------------------------------------------
# Точки старту епідемії (ті самі, що в лекції 15), координати – метри від центру міста
SEEDS = {'центр': (0.0, 0.0), 'північ': (-845.5, 3140.9), 'південь': (-845.5, -5229.2), 'захід': (-5111.9, -1127.4), 'схід': (2481.5, -1127.4)}

_AFF = None
def to_xy(lat, lon):
    """Широта/довгота (WGS84) -> метри моделі (x – схід, y – північ від центру). Афінне наближення UTM 35N
    за центроїдами будівель; похибка в межах міста – кілька метрів."""
    global _AFF
    if _AFF is None:
        B = load_buildings(); X = np.c_[B.lon.values, B.lat.values, np.ones(len(B))]
        _AFF = np.linalg.lstsq(X, np.c_[B.x_m.values, B.y_m.values], rcond=None)[0]
    lat = np.asarray(lat, float); lon = np.asarray(lon, float)
    xy = np.c_[np.ravel(lon), np.ravel(lat), np.ones(np.size(lat))] @ _AFF
    return (xy[:, 0], xy[:, 1]) if np.ndim(lat) else (float(xy[0, 0]), float(xy[0, 1]))
