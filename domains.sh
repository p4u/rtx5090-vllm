# Sourced by run-ui.sh and up.sh. ui_domains "$UI_DOMAIN" prints the entries one
# per line: comma-split, trimmed, empties dropped, deduped in order (first = primary).
ui_domains() {
  local d seen=","
  local -a parts=()
  IFS=',' read -ra parts <<< "${1-}" || true
  for d in ${parts[@]+"${parts[@]}"}; do
    d="${d#"${d%%[![:space:]]*}"}"; d="${d%"${d##*[![:space:]]}"}"
    [[ -z "$d" || "$seen" == *",$d,"* ]] && continue
    seen+="$d,"
    echo "$d"
  done
}
