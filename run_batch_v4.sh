#!/bin/bash
# run_batch_v4.sh
# Desain baru (geometri benar + patch offset waktu):
#   - fase geometri = --timeOffset, terstratifikasi di [0, PERIOD) (satu strata per run, urutan strata diacak
#     dengan seed tetap supaya run awal pun sudah tersebar)
#   - fase SAMA untuk semua jumlah satelit, semua kota, dan KEDUA protokol pada run yang sama (berpasangan)
#   - seed RNG = nomor run (sama untuk AODV dan OLSR)
#   - --phaseOffset = WARMUP (warm-up routing sebelum trafik; geometri tidak ikut digeser lagi oleh warm-up
#     karena timeOffset sudah menentukan geometri awal)
# Fase disimpan di $OUTDIR/phases_v4.csv (dibuat sekali, dipakai semua worker, dicek konsistensinya).
#
# Konstelasi: 550 km, 53 derajat, 10 bidang x (N/10). File orbit_N.csv dibuat otomatis bila belum ada.
#
# Pemakaian (dari ~/simulasi_proposal):
#   SMOKE=1 ./run_batch_v4.sh                                       # tes cepat
#   WORKER=0 NWORKERS=3 nohup ./run_batch_v4.sh > w0.log 2>&1 &     # jalankan WORKER=0,1,2
# Semua worker WAJIB memakai pengaturan yang sama (kecuali WORKER).
# Variabel: SATS, CITIES, PROTOS, N_RUNS, DURATION, WARMUP, PERIOD, PHASE_SEED, PROGRESS, OUTDIR, NS3_DIR

NS3_DIR="${NS3_DIR:-$HOME/ns-allinone-3.30/ns-3.30}"
OUTDIR="${OUTDIR:-$HOME/simulasi_proposal/hasil_v4}"
N_RUNS="${N_RUNS:-10}"
DURATION="${DURATION:-100}"
WARMUP="${WARMUP:-20}"
PERIOD="${PERIOD:-86400}"
PHASE_SEED="${PHASE_SEED:-20261116}"
INTERVAL=0.01
SRC="52.5200:13.4050"          # Berlin
WORKER="${WORKER:-0}"
NWORKERS="${NWORKERS:-1}"
PROGRESS="${PROGRESS:-10}"
ORBIT_DIR="src/leo/data/orbits/proposal"

read -r -a SATS <<< "${SATS:-20 30 40 50 60 70 80 90 100}"
read -r -a PROTOS <<< "${PROTOS:-aodv olsr}"

ALL_NAMES=(munich rome istanbul)
ALL_DSTS=("48.1351:11.5820" "41.9028:12.4964" "41.0082:28.9784")
read -r -a CITY_SEL <<< "${CITIES:-munich rome istanbul}"

if [ "$SMOKE" = "1" ]; then
  N_RUNS=1
  DURATION=10
  OUTDIR="${OUTDIR}_smoke"
  SATS=(60)
  CITY_SEL=(munich)
  PROGRESS=2
  echo "[SMOKE] tes cepat: 60 satelit, Munich, 1 run, durasi ${DURATION}s, warm-up ${WARMUP}s"
fi

for v in N_RUNS DURATION WARMUP PERIOD; do
  if ! [[ "${!v}" =~ ^[0-9]+$ ]] || [ "${!v}" -lt 1 ]; then echo "$v harus bilangan bulat >= 1 (sekarang '${!v}')"; exit 1; fi
done

NAMES=(); DSTS=()
for c in "${CITY_SEL[@]}"; do
  found=0
  for i in "${!ALL_NAMES[@]}"; do
    if [ "${ALL_NAMES[$i]}" = "$c" ]; then NAMES+=("$c"); DSTS+=("${ALL_DSTS[$i]}"); found=1; fi
  done
  if [ "$found" -eq 0 ]; then echo "Kota tidak dikenal: $c (pilihan: ${ALL_NAMES[*]})"; exit 1; fi
done

if ! [[ "$WORKER" =~ ^[0-9]+$ && "$NWORKERS" =~ ^[0-9]+$ ]] || [ "$NWORKERS" -lt 1 ] || [ "$WORKER" -ge "$NWORKERS" ]; then
  echo "WORKER harus 0..NWORKERS-1 (sekarang WORKER=$WORKER NWORKERS=$NWORKERS)"
  exit 1
fi

cd "$NS3_DIR" || { echo "NS3_DIR tidak ditemukan: $NS3_DIR"; exit 1; }
mkdir -p "$OUTDIR"

# ---- file orbit
for S in "${SATS[@]}"; do
  if ! [[ "$S" =~ ^[0-9]+$ ]] || [ $((S % 10)) -ne 0 ]; then
    echo "Jumlah satelit harus kelipatan 10 (10 bidang): $S"; exit 1
  fi
  F="$ORBIT_DIR/orbit_${S}.csv"
  WANT="550.0:53.0:10:$((S / 10))"
  if [ -f "$F" ]; then
    HAVE=$(head -n 1 "$F" | tr -d '[:space:]')
    if [ "$HAVE" != "$WANT" ]; then
      echo "File $F berisi '$HAVE' padahal seharusnya '$WANT'. Hapus atau perbaiki dulu."; exit 1
    fi
  else
    echo "$WANT" > "$F"
    echo "Dibuat: $F ($WANT)"
  fi
done

# ---- fase terstratifikasi (dibuat sekali; semua worker memakai berkas yang sama)
PF="$OUTDIR/phases_v4.csv"
HDR="# N_RUNS=$N_RUNS PHASE_SEED=$PHASE_SEED PERIOD=$PERIOD"
if [ ! -s "$PF" ]; then
  TMP="$PF.tmp.$$"
  {
    echo "$HDR"
    awk -v n="$N_RUNS" -v per="$PERIOD" -v seed="$PHASE_SEED" 'BEGIN{
      srand(seed)
      for (i = 0; i < n; i++) p[i] = i
      for (i = n - 1; i > 0; i--) { j = int(rand() * (i + 1)); t = p[i]; p[i] = p[j]; p[j] = t }
      for (r = 1; r <= n; r++) printf "%d,%.2f\n", r, (p[r - 1] + rand()) * per / n
    }'
  } > "$TMP"
  mv -n "$TMP" "$PF"; rm -f "$TMP"
fi
if [ "$(head -n 1 "$PF")" != "$HDR" ]; then
  echo "$PF dibuat dengan pengaturan lain: '$(head -n 1 "$PF")' (sekarang '$HDR')."
  echo "Pakai OUTDIR baru atau hapus berkas itu (dan semua hasil lama di folder tsb)."; exit 1
fi
NP=$(grep -c '^[0-9]' "$PF")
if [ "$NP" -ne "$N_RUNS" ]; then echo "$PF berisi $NP fase, seharusnya $N_RUNS."; exit 1; fi

# ---- mode waf
if ./waf --help 2>&1 | grep -q -- '--run-no-build'; then
  RUNFLAG="--run-no-build"
else
  RUNFLAG="--run"
  if [ "$NWORKERS" -gt 1 ]; then
    echo "waf tidak mendukung --run-no-build; beberapa worker dengan --run berisiko bentrok. Gunakan NWORKERS=1."
    exit 1
  fi
fi

# ---- biner harus mendukung --timeOffset (bila tidak, fase diabaikan diam-diam: berbahaya)
HELP=$(./waf $RUNFLAG "leo-delay --PrintHelp" 2>&1)
if ! echo "$HELP" | grep -q -- '--timeOffset'; then
  echo "Biner leo-delay belum mendukung --timeOffset. Pasang leo-delay-tracing-example-offset.cc lalu ./waf build."
  exit 1
fi
PROG_ARG=""
if [ "$PROGRESS" != "0" ]; then
  if echo "$HELP" | grep -q -- '--progress'; then PROG_ARG="--progress=$PROGRESS"
  else echo "Catatan: biner belum mendukung --progress; progres detail dimatikan."; fi
fi
echo "Mode waf: $RUNFLAG | worker $WORKER dari $NWORKERS | durasi ${DURATION}s | warm-up ${WARMUP}s | progres: ${PROG_ARG:-mati}"

{
  echo "SATS=${SATS[*]}"
  echo "CITIES=${NAMES[*]}"
  echo "PROTOS=${PROTOS[*]}"
  echo "N_RUNS=$N_RUNS"
  echo "DURATION=$DURATION"
  echo "WARMUP=$WARMUP"
  echo "PERIOD=$PERIOD"
  echo "PHASE_SEED=$PHASE_SEED"
  echo "NWORKERS=$NWORKERS"
} > "$OUTDIR/config.txt"

# ---- daftar job (urutan: run -> protokol -> satelit -> kota)
JOBS=()
for RUN in $(seq 1 "$N_RUNS"); do
  for PROTO in "${PROTOS[@]}"; do
    for S in "${SATS[@]}"; do
      for i in "${!NAMES[@]}"; do
        JOBS+=("$RUN|$S|${NAMES[$i]}|${DSTS[$i]}|$PROTO")
      done
    done
  done
done
TOTAL=${#JOBS[@]}

ASSIGNED=0; PENDING=0; IDX=-1
for J in "${JOBS[@]}"; do
  IDX=$((IDX + 1))
  IFS='|' read -r RUN S NAME DST PROTO <<< "$J"
  [ $(( (IDX + RUN) % NWORKERS )) -eq "$WORKER" ] || continue
  ASSIGNED=$((ASSIGNED + 1))
  [ -s "$OUTDIR/${S}sat_${NAME}_${PROTO}_run${RUN}.txt" ] && continue
  PENDING=$((PENDING + 1))
done
echo "Total job: $TOTAL | ditugaskan ke worker ini: $ASSIGNED | belum selesai: $PENDING"

DONE_W=$((ASSIGNED - PENDING)); EXEC=0; FAILED=0; IDX=-1
for J in "${JOBS[@]}"; do
  IDX=$((IDX + 1))
  IFS='|' read -r RUN S NAME DST PROTO <<< "$J"
  [ $(( (IDX + RUN) % NWORKERS )) -eq "$WORKER" ] || continue
  OUT="$OUTDIR/${S}sat_${NAME}_${PROTO}_run${RUN}.txt"
  [ -s "$OUT" ] && continue

  PHASE=$(awk -F, -v r="$RUN" '$1 == r {print $2}' "$PF")
  if [ -z "$PHASE" ]; then echo "[W$WORKER] fase run$RUN tidak ditemukan di $PF"; exit 1; fi

  T0=$(date +%s)
  if ./waf $RUNFLAG "leo-delay \
        --orbitFile=$ORBIT_DIR/orbit_${S}.csv \
        --islEnabled=true \
        --islRate=2Gbps \
        --routing=$PROTO \
        --source=$SRC \
        --destination=$DST \
        --latGws=20 --lonGws=20 \
        --duration=$DURATION \
        --interval=$INTERVAL \
        --phaseOffset=$WARMUP \
        --timeOffset=$PHASE \
        --rngSeed=$RUN $PROG_ARG" > "$OUT.part" 2>&1; then
    sed '/^PROGRESS /d' "$OUT.part" > "$OUT" && rm -f "$OUT.part"
    RECV=$(grep -c "UdpServer/Rx" "$OUT" || true)
    EL=$(( $(date +%s) - T0 ))
    EXEC=$((EXEC + 1)); DONE_W=$((DONE_W + 1))
    echo "$PROTO $S $NAME $RUN $EL $RECV $PHASE" >> "$OUTDIR/durasi.log"
    echo "[W$WORKER ${DONE_W}/${ASSIGNED}] $(date +%H:%M) ${PROTO} ${S}sat ${NAME} run${RUN} fase=${PHASE} -> paket=${RECV} (${EL}s)"
  else
    FAILED=$((FAILED + 1))
    echo "[W$WORKER] GAGAL: ${PROTO} ${S}sat ${NAME} run${RUN} (lihat $OUT.part)"
    echo "W$WORKER ${PROTO} ${S}sat ${NAME} run${RUN} fase=${PHASE}" >> "$OUTDIR/gagal.log"
  fi
done

echo "[W$WORKER] Selesai. Dijalankan: $EXEC, gagal: $FAILED"
