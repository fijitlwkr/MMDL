#!/usr/bin/env bash
# Download wave 1 of extra Honey-Data-V2 subsets (about 2.4 GB) into raw_honey/.
# Run from ~/2026f/MMDL/dataset/rft_pool/ :   bash download_wave1.sh 2>&1 | tee dl_wave1.log
# Sequential, retries 8 times per call, xet disabled (the xet backend failed overnight on 11-09).
# Uses your existing `hf auth login` session. No token is read or written here.
export HF_HUB_DISABLE_XET=1
REPO=HoneyDataV2/Honey-Data-V2
REV=25784240288a1b7af0325554eebd5973df5efe60

for SUB in \
  "STEM/AI2D" "STEM/ScienceQA" "STEM/MathV360K_TQA" "General/tqa_en" \
  "STEM/Geometry3K" "STEM/GeoQA+" "Chart/TabMWP" "Chart/ChartQA"; do
  echo "=== $SUB"
  for i in 1 2 3 4 5 6 7 8; do
    hf download "$REPO" --repo-type dataset --revision "$REV" \
      --local-dir raw_honey --max-workers 2 --include "$SUB/*.parquet" && break
    echo "retry $i for $SUB"; sleep 30
  done
done

echo "--- parquet files per subset"
for SUB in STEM/AI2D STEM/ScienceQA STEM/MathV360K_TQA General/tqa_en STEM/Geometry3K "STEM/GeoQA+" Chart/TabMWP Chart/ChartQA; do
  printf "%-22s %s\n" "$SUB" "$(ls raw_honey/$SUB/*.parquet 2>/dev/null | wc -l)"
done
