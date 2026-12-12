#!/usr/bin/env bash
set -euo pipefail

report_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
lab_dir="$(dirname "$report_dir")"
notebook="$lab_dir/ЛР10_Михальчук.ipynb"
output_dir="$report_dir/out"
final_pdf="$report_dir/Звіт 10 Михальчука Антона.pdf"

mkdir -p "$output_dir"
"$lab_dir/../.venv/bin/python" -m \
  jupyter nbconvert --to html --HTMLExporter.embed_images=True \
  --output-dir "$output_dir" --output notebook "$notebook"

"$report_dir/../../../../.venv/bin/python" "$report_dir/render_notebook.py"
python3 "$report_dir/../../../../.claude/skills/lviv-polytechnic-latex-report/scripts/render_report.py" "$report_dir/report.tex"
pdfunite "$output_dir/report.pdf" "$output_dir/notebook.pdf" "$final_pdf"
rm -f "$report_dir/report.pdf"
