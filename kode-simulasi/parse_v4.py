#!/usr/bin/env python3
"""
parse_v4.py

Mem-parsing hasil batch desain baru (run_batch_v4.sh): fase geometri terstratifikasi (--timeOffset),
fase dan seed SAMA untuk AODV dan OLSR pada run yang sama (desain berpasangan).
Nama file: {sat}sat_{kota}_{protokol}_run{N}.txt di folder hasil (bawaan ~/simulasi_proposal/hasil_v4).
DURASI, N_RUNS dibaca dari config.txt; fase dari phases_v4.csv.

Per sel (satelit x kota x protokol):
  success rate (+ selang Wilson 95%), PDR run sukses (mean, CI95 t), PDR semua run (mean, CI95 t),
  delay dan throughput dari run sukses.
Per (satelit x kota), perbandingan berpasangan AODV vs OLSR pada run yang dimiliki KEDUANYA:
  - success: tabel diskordan, uji McNemar eksak (binomial) dan Fisher eksak (pembanding tak berpasangan)
  - PDR semua run: selisih rata-rata (AODV - OLSR), CI95 t, uji Wilcoxon bertanda (bila ada selisih != 0)
  - delay: selisih berpasangan hanya pada run yang sukses di kedua protokol
Juga ringkasan gabungan per jumlah satelit (semua kota digabung; satu run per fase, jadi kota bukan
ulangan independen -> bersifat indikatif).

Pemakaian:
  python parse_v4.py [folder_hasil]
Keluaran (di folder induk folder hasil): rekap_v4.csv, rekap_v4_perrun.csv, rekap_v4_berpasangan.csv
"""
import csv
import math
import os
import re
import sys
from collections import defaultdict

import numpy as np
from scipy import stats

HASIL_DIR = os.path.expanduser(sys.argv[1] if len(sys.argv) > 1 else "~/simulasi_proposal/hasil_v4")
INTERVAL = 0.01
PACKET_SIZE_BYTES = 1024
DISTANCE_KM = {"munich": 504, "rome": 1181, "istanbul": 1732}
PAIR_ORDER = ["munich", "rome", "istanbul"]

FILE_RE = re.compile(r'^(?P<sat>\d+)sat_(?P<pair>[a-z]+)_(?P<proto>aodv|olsr)_run(?P<run>\d+)\.txt$')
RX_RE = re.compile(r'^\+(?P<time>[\d.]+)ns:/NodeList/(?P<node>\d+)/ApplicationList/\d+/'
                   r'\$ns3::UdpServer/Rx:(?P<uid>\d+):(?P<seq>\d+):\+(?P<delay>[\d.]+)ns$')


def read_config(d):
    cfg = {}
    p = os.path.join(d, "config.txt")
    if os.path.exists(p):
        for line in open(p):
            if "=" in line:
                k, v = line.strip().split("=", 1)
                cfg[k] = v
    return cfg


def read_phases(d):
    ph = {}
    p = os.path.join(d, "phases_v4.csv")
    if os.path.exists(p):
        for line in open(p):
            if re.match(r"^\d+,", line):
                r, v = line.strip().split(",")[:2]
                ph[int(r)] = float(v)
    return ph


def mean_ci95(v):
    v = np.array(v, dtype=float)
    n = len(v)
    if n == 0:
        return float("nan"), float("nan")
    m = float(v.mean())
    if n < 2:
        return m, float("nan")
    if v.std(ddof=1) == 0:
        return m, 0.0
    return m, float(stats.sem(v) * stats.t.ppf(0.975, n - 1))


def wilson(k, n, z=1.959964):
    if n == 0:
        return float("nan"), float("nan")
    p = k / n
    d = 1 + z * z / n
    c = (p + z * z / (2 * n)) / d
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return max(0.0, c - h) * 100, min(1.0, c + h) * 100


def binom_p(k, n):
    if n == 0:
        return float("nan")
    try:
        return float(stats.binomtest(k, n, 0.5).pvalue)
    except AttributeError:
        return float(stats.binom_test(k, n, 0.5))


def parse_file(path):
    d = []
    with open(path, "r", errors="ignore") as f:
        for line in f:
            m = RX_RE.match(line.strip())
            if m:
                d.append(float(m.group("delay")) / 1e6)
    return d


def fmt(m, c, dg=2):
    if m != m:
        return "-"
    if c != c:
        return f"{m:.{dg}f} (CI -)"
    return f"{m:.{dg}f} ±{c:.{dg}f}"


def pair_key(p):
    return PAIR_ORDER.index(p) if p in PAIR_ORDER else 99


def paired_stats(recs_a, recs_o):
    """recs_*: dict run -> rec. Pakai run yang dimiliki keduanya."""
    runs = sorted(set(recs_a) & set(recs_o))
    n = len(runs)
    ok_a = np.array([recs_a[r]["n_rx"] > 0 for r in runs])
    ok_o = np.array([recs_o[r]["n_rx"] > 0 for r in runs])
    both = int((ok_a & ok_o).sum()); only_a = int((ok_a & ~ok_o).sum())
    only_o = int((~ok_a & ok_o).sum()); neither = int((~ok_a & ~ok_o).sum())
    p_mc = binom_p(min(only_a, only_o), only_a + only_o) if only_a + only_o else 1.0
    try:
        p_fi = float(stats.fisher_exact([[int(ok_a.sum()), n - int(ok_a.sum())],
                                         [int(ok_o.sum()), n - int(ok_o.sum())]])[1])
    except Exception:
        p_fi = float("nan")
    dif = np.array([recs_a[r]["pdr"] - recs_o[r]["pdr"] for r in runs])
    dm, dc = mean_ci95(dif)
    p_w = float("nan")
    if n >= 1 and np.any(dif != 0):
        try:
            p_w = float(stats.wilcoxon(dif).pvalue)
        except Exception:
            pass
    both_idx = [r for r in runs if recs_a[r]["n_rx"] > 0 and recs_o[r]["n_rx"] > 0]
    dd = np.array([recs_a[r]["delay_ms"] - recs_o[r]["delay_ms"] for r in both_idx])
    ddm, ddc = mean_ci95(dd)
    return dict(n_pair=n, both_ok=both, only_aodv=only_a, only_olsr=only_o, neither=neither,
                p_mcnemar=p_mc, p_fisher=p_fi, d_pdr=dm, d_pdr_ci=dc, p_wilcoxon=p_w,
                n_delay_pair=len(both_idx), d_delay_ms=ddm, d_delay_ci=ddc)


def main():
    if not os.path.isdir(HASIL_DIR):
        sys.exit(f"Folder tidak ditemukan: {HASIL_DIR}")
    cfg = read_config(HASIL_DIR)
    duration = float(cfg.get("DURATION", 100))
    n_exp = int(cfg.get("N_RUNS", 10))
    max_packets = int(round(duration / INTERVAL))
    phases = read_phases(HASIL_DIR)
    if not cfg:
        print("Peringatan: config.txt tidak ada; memakai DURATION=100, N_RUNS=10.")
    print(f"Durasi {duration:g} s -> penyebut PDR {max_packets} paket | run per sel diharapkan {n_exp}")

    recs = {}
    for fn in sorted(os.listdir(HASIL_DIR)):
        m = FILE_RE.match(fn)
        if not m:
            continue
        sat, pair, proto, run = int(m["sat"]), m["pair"], m["proto"], int(m["run"])
        dl = parse_file(os.path.join(HASIL_DIR, fn))
        n_rx = len(dl)
        recs[(sat, pair, proto, run)] = dict(
            sat=sat, pair=pair, proto=proto, run=run, phase=phases.get(run, float("nan")),
            n_rx=n_rx, pdr=n_rx / max_packets * 100,
            delay_ms=float(np.mean(dl)) if n_rx else float("nan"),
            thr_kbps=n_rx * PACKET_SIZE_BYTES * 8 / duration / 1000 if n_rx else float("nan"))
    if not recs:
        sys.exit(f"Tidak ada file hasil yang cocok pola di {HASIL_DIR}")

    cells = defaultdict(list)
    for (s, p, pr, r), v in recs.items():
        cells[(s, p, pr)].append(v)

    summary = []
    for (s, p, pr), rs in cells.items():
        succ = [x for x in rs if x["n_rx"] > 0]
        lo, hi = wilson(len(succ), len(rs))
        pm, pc = mean_ci95([x["pdr"] for x in succ])
        am, ac = mean_ci95([x["pdr"] for x in rs])
        dm, dc = mean_ci95([x["delay_ms"] for x in succ])
        tm, tc = mean_ci95([x["thr_kbps"] for x in succ])
        summary.append(dict(sats=s, pair=p, distance_km=DISTANCE_KM.get(p, ""), proto=pr,
                            n_runs=len(rs), n_success=len(succ), success_rate_pct=100 * len(succ) / len(rs),
                            success_lo95=lo, success_hi95=hi, pdr_succ_mean=pm, pdr_succ_ci=pc,
                            pdr_all_mean=am, pdr_all_ci=ac, delay_mean_ms=dm, delay_ci_ms=dc,
                            thr_mean_kbps=tm, thr_ci_kbps=tc))
    summary.sort(key=lambda r: (pair_key(r["pair"]), r["sats"], r["proto"]))

    print("=" * 104)
    print("REKAP: PDR/delay/throughput dari RUN SUKSES (mean ±CI95%); success rate dengan selang Wilson 95%")
    print("=" * 104)
    cur = None
    for r in summary:
        if r["pair"] != cur:
            cur = r["pair"]
            print(f"\n>> Berlin - {cur} ({r['distance_km']} km)")
            print(f"{'Sat':>4} {'Proto':<5} {'Sukses':>8} {'Wilson 95%':>13} {'PDR sukses %':>16} "
                  f"{'PDR semua %':>16} {'Delay ms':>15} {'Thr kbps':>18}")
            print("-" * 104)
        flag = "" if r["n_runs"] == n_exp else f"  [{r['n_runs']}/{n_exp} run]"
        print(f"{r['sats']:>4} {r['proto']:<5} {r['n_success']:>3}/{r['n_runs']:<4} "
              f"{r['success_lo95']:>5.0f}-{r['success_hi95']:<5.0f}% "
              f"{fmt(r['pdr_succ_mean'], r['pdr_succ_ci']):>16} {fmt(r['pdr_all_mean'], r['pdr_all_ci']):>16} "
              f"{fmt(r['delay_mean_ms'], r['delay_ci_ms']):>15} {fmt(r['thr_mean_kbps'], r['thr_ci_kbps']):>18}{flag}")

    # ---- berpasangan
    paired = []
    keys = sorted({(s, p) for (s, p, pr) in cells}, key=lambda k: (pair_key(k[1]), k[0]))
    for (s, p) in keys:
        a = {x["run"]: x for x in cells.get((s, p, "aodv"), [])}
        o = {x["run"]: x for x in cells.get((s, p, "olsr"), [])}
        if not a or not o:
            continue
        st = paired_stats(a, o)
        paired.append(dict(sats=s, pair=p, **st))
    print("\n" + "=" * 104)
    print("PERBANDINGAN BERPASANGAN AODV vs OLSR (run yang dimiliki keduanya; selisih = AODV - OLSR)")
    print("=" * 104)
    print(f"{'Sat':>4} {'Kota':<9} {'n':>3} {'dua':>4} {'A saja':>6} {'O saja':>6} {'tdk':>4} "
          f"{'McNemar p':>10} {'Fisher p':>9} {'dPDR % (CI95)':>18} {'Wilcoxon p':>10} {'dDelay ms (n)':>18}")
    for r in paired:
        dd = "-" if r["d_delay_ms"] != r["d_delay_ms"] else f"{fmt(r['d_delay_ms'], r['d_delay_ci'])} ({r['n_delay_pair']})"
        wp = "-" if r["p_wilcoxon"] != r["p_wilcoxon"] else f"{r['p_wilcoxon']:.3f}"
        print(f"{r['sats']:>4} {r['pair']:<9} {r['n_pair']:>3} {r['both_ok']:>4} {r['only_aodv']:>6} {r['only_olsr']:>6} "
              f"{r['neither']:>4} {r['p_mcnemar']:>10.3f} {r['p_fisher']:>9.3f} "
              f"{fmt(r['d_pdr'], r['d_pdr_ci']):>18} {wp:>10} {dd:>18}")
    print("dua = sukses di kedua protokol; A saja/O saja = hanya satu protokol sukses (diskordan); tdk = gagal di keduanya.")
    print("Bila A saja + O saja = 0, McNemar p = 1 (tidak ada informasi perbedaan). n kecil -> CI sangat lebar.")

    # ---- gabungan per jumlah satelit
    print("\n" + "-" * 104)
    print("GABUNGAN per jumlah satelit (semua kota; INDIKATIF, run antar kota memakai fase yang sama)")
    print("-" * 104)
    print(f"{'Sat':>4} {'n pasang':>9} {'A saja':>7} {'O saja':>7} {'McNemar p':>10} {'dPDR % (CI95)':>20}")
    pooled = defaultdict(lambda: [0, 0, 0, []])
    for r in paired:
        g = pooled[r["sats"]]
        g[0] += r["n_pair"]; g[1] += r["only_aodv"]; g[2] += r["only_olsr"]
    for (s, p, pr, run), v in recs.items():
        if pr != "aodv":
            continue
        o = recs.get((s, p, "olsr", run))
        if o:
            pooled[s][3].append(v["pdr"] - o["pdr"])
    for s in sorted(pooled):
        n, a, o, d = pooled[s]
        m, c = mean_ci95(d)
        print(f"{s:>4} {n:>9} {a:>7} {o:>7} {binom_p(min(a, o), a + o) if a + o else 1.0:>10.3f} {fmt(m, c):>20}")

    # ---- simpan
    out_dir = os.path.dirname(os.path.abspath(HASIL_DIR))

    def rnd(d):
        return {k: (round(v, 4) if isinstance(v, float) else v) for k, v in d.items()}

    with open(os.path.join(out_dir, "rekap_v4.csv"), "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(summary[0].keys()))
        w.writeheader(); [w.writerow(rnd(r)) for r in summary]
    pr_rows = sorted(recs.values(), key=lambda r: (pair_key(r["pair"]), r["sat"], r["proto"], r["run"]))
    with open(os.path.join(out_dir, "rekap_v4_perrun.csv"), "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=["sat", "pair", "proto", "run", "phase", "n_rx", "pdr", "delay_ms", "thr_kbps"])
        w.writeheader(); [w.writerow(rnd({k: r[k] for k in w.fieldnames})) for r in pr_rows]
    if paired:
        with open(os.path.join(out_dir, "rekap_v4_berpasangan.csv"), "w", newline="") as f:
            w = csv.DictWriter(f, fieldnames=list(paired[0].keys()))
            w.writeheader(); [w.writerow(rnd(r)) for r in paired]
    print(f"\nTersimpan di {out_dir}: rekap_v4.csv, rekap_v4_perrun.csv" + (", rekap_v4_berpasangan.csv" if paired else ""))
    print("Catatan: success rate dari semua run; PDR/delay/throughput 'sukses' hanya dari run sukses.")


if __name__ == "__main__":
    main()
