#!/usr/bin/env python3
"""
status_60_90.py - pantau progres batch run_60_90.sh secara real-time.

Pemakaian:
  python status_60_90.py                 # tampilkan status sekali
  python status_60_90.py --watch 10      # perbarui tiap 10 detik (Ctrl+C untuk keluar; simulasi tidak berhenti)
  python status_60_90.py --dir <folder>  # folder hasil lain (default ~/simulasi_proposal/hasil_60_90)

Yang ditampilkan:
  - jumlah job selesai / berjalan / sisa, bar progres, dan perkiraan sisa waktu
  - tiap run yang sedang berjalan: protokol, jumlah satelit, kota, lama berjalan, dan
    waktu simulasi saat ini (dari baris PROGRESS bila biner mendukung --progress; jika tidak,
    dari paket terakhir yang diterima)
  - ringkasan per (protokol, jumlah satelit): run selesai, rata-rata durasi, run yang menerima paket
Hanya membaca file; tidak mengubah apa pun pada simulasi.
"""
import argparse
import math
import os
import re
import subprocess
import sys
import time
from collections import defaultdict
from datetime import datetime, timedelta

CITY_BY_DST = {"48.1351:11.5820": "munich", "41.9028:12.4964": "rome", "41.0082:28.9784": "istanbul"}
LEGACY_ORBIT = {0: 50, 1: 100, 2: 150, 3: 200}

# Perkiraan awal durasi per run (detik) untuk durasi simulasi 100 s, dari ekstrapolasi
# pengukuran batch sebelumnya. Dipakai hanya sampai ada sampel nyata di durasi.log.
PRIOR = {
    "aodv": {50: 23, 60: 27, 70: 32, 80: 37, 90: 41, 100: 46, 150: 90, 200: 160},
    "olsr": {50: 535, 60: 950, 70: 1540, 80: 2340, 90: 3390, 100: 4700},
}


def prior(proto, sat):
    d = PRIOR.get(proto, {})
    if sat in d:
        return float(d[sat])
    ks = sorted(d)
    if len(ks) < 2:
        return 60.0
    lo = [k for k in ks if k < sat]
    hi = [k for k in ks if k > sat]
    a, b = (lo[-1], hi[0]) if lo and hi else ((ks[-2], ks[-1]) if not hi else (ks[0], ks[1]))
    e = math.log(d[b] / d[a]) / math.log(b / a)
    return float(d[a] * (sat / a) ** e)


def fmt_dur(sec):
    sec = int(max(0, sec))
    h, r = divmod(sec, 3600)
    m, s = divmod(r, 60)
    if h:
        return f"{h} j {m:02d} m"
    if m:
        return f"{m} m {s:02d} d"
    return f"{s} d"


def bar(frac, width=34):
    frac = max(0.0, min(1.0, frac))
    n = int(round(frac * width))
    return "[" + "#" * n + "-" * (width - n) + "]"


def parse_etime(s):
    s = s.strip()
    days = 0
    if "-" in s:
        d, s = s.split("-", 1)
        days = int(d)
    parts = [int(x) for x in s.split(":")]
    while len(parts) < 3:
        parts.insert(0, 0)
    h, m, sec = parts
    return days * 86400 + h * 3600 + m * 60 + sec


def read_config(d):
    cfg = {}
    p = os.path.join(d, "config.txt")
    if os.path.exists(p):
        for line in open(p):
            if "=" in line:
                k, v = line.strip().split("=", 1)
                cfg[k] = v
    return cfg


def tail_text(path, nbytes=16384):
    try:
        with open(path, "rb") as f:
            f.seek(0, os.SEEK_END)
            size = f.tell()
            f.seek(max(0, size - nbytes))
            return f.read().decode("utf-8", "ignore")
    except OSError:
        return ""


def ps_lines(ps_file=None):
    if ps_file:
        return open(ps_file).read().splitlines()
    try:
        out = subprocess.run(["ps", "-eo", "etime,args"], capture_output=True, text=True).stdout
    except OSError:
        return []
    return out.splitlines()


def find_running(outdir, ps_file=None):
    jobs, others = [], 0
    for line in ps_lines(ps_file):
        if "ns3.30-leo-delay" not in line or "--orbitFile=" not in line:
            continue
        m = re.match(r"\s*(\S+)\s+(.*)", line)
        if not m:
            continue
        etime, args = m.group(1), m.group(2)

        def opt(name):
            mm = re.search(r"--%s=(\S+)" % name, args)
            return mm.group(1) if mm else None

        om = re.search(r"orbit_s?(\d+)\.csv", opt("orbitFile") or "")
        if not om:
            continue
        v = int(om.group(1))
        sat = v if v >= 10 else LEGACY_ORBIT.get(v, v)
        proto = opt("routing")
        city = CITY_BY_DST.get(opt("destination") or "", None)
        run = opt("rngSeed")
        if not (proto and city and run):
            others += 1
            continue
        part = os.path.join(outdir, f"{sat}sat_{city}_{proto}_run{run}.txt.part")
        if not os.path.exists(part):
            others += 1
            continue
        phase = float(opt("phaseOffset") or 0)
        dur = float(opt("duration") or 0)
        jobs.append(dict(proto=proto, sat=sat, city=city, run=int(run), phase=phase,
                         total=phase + dur + 1.0, elapsed=parse_etime(etime), part=part))
    return jobs, others


def sim_time(part, total):
    txt = tail_text(part)
    t = None
    for m in re.finditer(r"PROGRESS t=([\d.]+) total=([\d.]+)", txt):
        t = float(m.group(1))
    if t is not None:
        return t, "progres"
    last = None
    for m in re.finditer(r"^\+(\d+)(?:\.\d+)?ns:/NodeList", txt, re.M):
        last = int(m.group(1))
    if last is not None:
        return last / 1e9, "paket terakhir"
    return None, None


def build(outdir, ps_file=None):
    cfg = read_config(outdir)
    if not cfg:
        return None
    sats = [int(x) for x in cfg["SATS"].split()]
    cities = cfg["CITIES"].split()
    protos = cfg["PROTOS"].split()
    n_runs = int(cfg["N_RUNS"])
    nworkers = int(cfg.get("NWORKERS", "1"))

    jobs = [(r, p, s, c) for r in range(1, n_runs + 1) for p in protos for s in sats for c in cities]
    done = set()
    for (r, p, s, c) in jobs:
        f = os.path.join(outdir, f"{s}sat_{c}_{p}_run{r}.txt")
        if os.path.exists(f) and os.path.getsize(f) > 0:
            done.add((r, p, s, c))

    samples = defaultdict(list)       # (proto, sat) -> [durasi detik]
    got = defaultdict(lambda: [0, 0])  # (proto, sat) -> [run dengan paket, run tercatat]
    lp = os.path.join(outdir, "durasi.log")
    if os.path.exists(lp):
        for line in open(lp):
            x = line.split()
            if len(x) >= 6:
                proto, sat, city, run, el, recv = x[0], int(x[1]), x[2], int(x[3]), float(x[4]), int(x[5])
                samples[(proto, sat)].append(el)
                got[(proto, sat)][1] += 1
                if recv > 0:
                    got[(proto, sat)][0] += 1

    running, others = find_running(outdir, ps_file)
    run_keys = {(j["run"], j["proto"], j["sat"], j["city"]) for j in running}

    def mean_dur(proto, sat):
        v = samples.get((proto, sat))
        return (sum(v) / len(v), True) if v else (prior(proto, sat), False)

    # perkiraan sisa untuk tiap job berjalan
    remaining_running = 0.0
    for j in running:
        t, src = sim_time(j["part"], j["total"])
        j["t"], j["src"] = t, src
        frac = (t / j["total"]) if (t is not None and j["total"] > 0) else None
        j["frac"] = frac
        md, _ = mean_dur(j["proto"], j["sat"])
        if frac is not None and frac >= 0.05:
            rem = j["elapsed"] * (1 - frac) / frac
        else:
            rem = max(md - j["elapsed"], md * 0.1)
        j["rem"] = rem
        remaining_running += rem

    pending = [k for k in jobs if k not in done and k not in run_keys]
    real_samples = True
    rem_pending = 0.0
    for (r, p, s, c) in pending:
        md, real = mean_dur(p, s)
        real_samples = real_samples and real
        rem_pending += md
    par = max(1, min(nworkers, len(running) if running else nworkers))
    eta = (remaining_running + rem_pending) / par

    return dict(cfg=cfg, sats=sats, cities=cities, protos=protos, n_runs=n_runs, nworkers=nworkers,
                total=len(jobs), done=done, running=running, others=others, pending=pending,
                samples=samples, got=got, eta=eta, real=real_samples, jobs=jobs,
                failed=_count_lines(os.path.join(outdir, "gagal.log")))


def _count_lines(p):
    return sum(1 for _ in open(p)) if os.path.exists(p) else 0


def render(outdir, ps_file=None):
    d = build(outdir, ps_file)
    now = datetime.now()
    out = []
    if d is None:
        return (f"Belum ada config.txt di {outdir}.\n"
                "Jalankan run_60_90.sh dulu (file config.txt dibuat otomatis saat worker mulai).")
    n_done, n_run, n_pend, total = len(d["done"]), len(d["running"]), len(d["pending"]), d["total"]
    out.append(f"=== Status simulasi {now:%d/%m %H:%M:%S} | {d['cfg'].get('SATS')} satelit, "
               f"durasi {d['cfg'].get('DURATION')} s, {d['n_runs']} run, {d['nworkers']} worker ===")
    out.append(f"Selesai {n_done}/{total} ({100*n_done/total:.1f}%) | berjalan {n_run} | menunggu {n_pend}"
               + (f" | GAGAL {d['failed']}" if d["failed"] else ""))
    out.append(bar(n_done / total) + f" {100*n_done/total:.1f}%")
    if n_done == total:
        out.append("SEMUA JOB SELESAI.")
    else:
        fin = now + timedelta(seconds=d["eta"])
        note = "" if d["real"] else "  (perkiraan awal; makin akurat setelah beberapa run selesai)"
        out.append(f"Perkiraan sisa waktu: ±{fmt_dur(d['eta'])} (selesai sekitar {fin:%d/%m %H:%M}){note}")

    out.append("")
    out.append("--- Run yang sedang berjalan ---")
    if not d["running"]:
        out.append("(tidak ada proses simulasi yang berjalan di folder ini)")
    for j in sorted(d["running"], key=lambda x: (x["proto"], x["sat"], x["city"])):
        if j["t"] is None:
            prog = "waktu simulasi: belum ada keluaran (warm-up / belum ada paket)"
        else:
            prog = (f"waktu simulasi {j['t']:.0f}/{j['total']:.0f} s "
                    f"({100*j['frac']:.0f}%, {j['src']})")
        out.append(f"{j['proto'].upper():<4} {j['sat']:>3} sat {j['city']:<8} run{j['run']:<2} "
                   f"berjalan {fmt_dur(j['elapsed']):>9} | {prog} | sisa ~{fmt_dur(j['rem'])}")
    if d["others"]:
        out.append(f"({d['others']} proses leo-delay lain di luar folder ini tidak ditampilkan)")

    out.append("")
    out.append("--- Ringkasan per protokol dan jumlah satelit ---")
    out.append(f"{'Proto':<5} {'Sat':>4} {'Selesai':>9} {'Rata2 durasi':>14} {'Run dg paket':>13}")
    for p in d["protos"]:
        for s in d["sats"]:
            tot = d["n_runs"] * len(d["cities"])
            nd = sum(1 for (r, pp, ss, c) in d["done"] if pp == p and ss == s)
            sm = d["samples"].get((p, s))
            md = fmt_dur(sum(sm) / len(sm)) if sm else "-"
            g = d["got"].get((p, s))
            gs = f"{g[0]}/{g[1]}" if g and g[1] else "-"
            out.append(f"{p.upper():<5} {s:>4} {nd:>4}/{tot:<4} {md:>14} {gs:>13}")
    return "\n".join(out)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dir", default="~/simulasi_proposal/hasil_60_90")
    ap.add_argument("--watch", type=float, default=0, help="perbarui tiap N detik")
    ap.add_argument("--ps-file", default=None, help=argparse.SUPPRESS)
    a = ap.parse_args()
    outdir = os.path.expanduser(a.dir)
    if not os.path.isdir(outdir):
        print(f"Folder tidak ditemukan: {outdir}")
        sys.exit(1)
    if a.watch <= 0:
        print(render(outdir, a.ps_file))
        return
    try:
        while True:
            txt = render(outdir, a.ps_file)
            sys.stdout.write("\033[H\033[J" + txt + f"\n\n(diperbarui tiap {a.watch:g} detik; Ctrl+C untuk keluar, simulasi tetap berjalan)\n")
            sys.stdout.flush()
            time.sleep(a.watch)
    except KeyboardInterrupt:
        print()


if __name__ == "__main__":
    main()
