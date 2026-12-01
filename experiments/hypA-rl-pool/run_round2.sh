#!/usr/bin/env bash
# 2차 선별 패키지 생성 + 업로드. 실행 위치: ~/2026f/MMDL/dataset/rft_pool/
# 실행: bash run_round2.sh
set -e
V=~/2026f/MMDL/dataset/honey-data-v2/honey_stats/.venv/bin/python
IDX=~/2026f/MMDL/dataset/honey-data-v2/honey_stats/out/prep
$V d3_select_decontaminate.py d2_out d2_out_v4 --index_dir $IDX --only omr --quota omr=80,800,1500 --blocklist bad_items.txt --out d3_out4
python3 d4_format.py --d3 d3_out4 --out d4_out_omr2
python3 d6b_make_screen2.py --omr_dir d4_out_omr2 --first_dir d4_out2 --out d4_out_screen2
export HF_HUB_DISABLE_XET=1
hf upload MMDL-team4/hypA-rl-data d4_out_screen2/screen_pkg screen_v2 --repo-type dataset --commit-message "round-2 screening: OMR reserve + ChartQA/TallyQA reserve"
