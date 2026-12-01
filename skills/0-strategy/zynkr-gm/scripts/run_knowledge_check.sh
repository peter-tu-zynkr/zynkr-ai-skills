#!/bin/bash
# zynkr-gm: the weekly knowledge check's runner (SKB-153).
#
# WHAT IT DOES
#   When the week's check is due it starts one headless Claude session that makes the read calls
#   knowledge_check.py planned. Two hooks (knowledge_hooks.py) save every result as the tool returned
#   it and refuse every call that is not in the plan. The script then judges the saved results. A run
#   writes one row to the `Check log` tab and mails the owner only when something drifted. It fixes
#   nothing.
#
# WHY A TICK, NOT A TIMED JOB
#   launchd fires in the machine's local time and has no timezone field. So launchd only supplies a
#   heartbeat, and `knowledge_check.py due` decides on the config's clock. Nothing due means this
#   script exits in milliseconds without starting Claude.
#
# WHY THE EXIT CODE IS NOT TRUSTED
#   `claude -p` exits 0 even when its answer is "I could not do this". The week is stamped done only
#   when receipt.json says ok for this very week. knowledge_check.py writes that file after it has
#   read the row back, from results the hook saved, so the session cannot write it by hand. Anything
#   else counts as an attempt. After MAX_ATTEMPTS the week gives up; the Monday brief then finds no
#   row and says the check did not run.
#
# Usage: run_knowledge_check.sh [--now] [--no-deliver | --rehearse] [--dry-run] [--at=<ISO time>]
#   --now         run although the check is not due, or already ran this week. A delivered run
#                 counts as the week's run.
#   --no-deliver  report only: no row, no mail, no stamp. Prints the report.
#   --rehearse    plan the row and the mail, and have the guard stop both once they match the plan.
#                 Nothing is written or sent, and nothing is stamped.
#   --dry-run     print what would run. Starts nothing.
#   --at=         an ISO time with its offset, used instead of the clock (a test).
# Exits 0 (nothing due, the run delivered, or a report-only run finished), 1 (the run did not
# deliver), 2 (the setup is wrong) or 3 (BUSY: another run holds the lock).
#
# Overrides, for a test: ZYNKR_GM_CONFIG, ZYNKR_GM_KC_STATE, ZYNKR_GM_KC_LOG, ZYNKR_GM_KC_ACCEPTED,
# and ZYNKR_GM_KC_CLAUDE (the command run instead of `claude`; it also skips the network check).
#
# WHY THE WHOLE SCRIPT SITS IN ONE { } BLOCK
#   bash reads a script as it runs it, and /skill-sync rewrites this file in place. A run in progress
#   would go on reading the new file from the old position: on 19 Nov 2026 an edit made during a run
#   ended it with a syntax error after the session had finished. Inside one block, bash has read
#   everything before it runs anything, and every path ends in `exit`.
{
set -uo pipefail
[ -n "${HOME:-}" ] || { echo "HOME is not set" >&2; exit 2; }
export PATH="$HOME/.local/bin:/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin"

STATE_DIR="${ZYNKR_GM_KC_STATE:-$HOME/.local/state/zynkr/gm-knowledge-check}"
LOG="${ZYNKR_GM_KC_LOG:-$HOME/Library/Logs/zynkr-gm-knowledge-check.log}"
CFG="${ZYNKR_GM_CONFIG:-$HOME/.config/zynkr/gm.json}"
MAX_ATTEMPTS=3        # give up after this many runs that did not deliver, in one ISO week
LIMIT=1200            # seconds; a normal run takes two to four minutes

NOW=0; DRY=0; MODE=deliver; AT=""
for a in "$@"; do
  case "$a" in
    --now)        NOW=1 ;;
    --no-deliver) MODE=report ;;
    --rehearse)   MODE=rehearse ;;
    --dry-run)    DRY=1 ;;
    --at=*)       AT="${a#--at=}" ;;
    *) echo "unknown arg: $a" >&2; exit 2 ;;
  esac
done

mkdir -p "$STATE_DIR/runs" "$(dirname "$LOG")" || { echo "cannot make $STATE_DIR" >&2; exit 2; }
chmod 700 "$STATE_DIR" "$STATE_DIR/runs" 2>/dev/null   # run folders hold the text of private documents

log() { printf '%s %s\n' "$(date '+%Y-%m-%dT%H:%M:%S%z')" "$*" >> "$LOG"; }
# A run started by hand also says on the terminal what the log says.
fatal() { log "FATAL $*"; echo "FATAL $*" >&2; exit 2; }

HERE="$(cd "$(dirname "$0")" && pwd)"
CHECK="$HERE/knowledge_check.py"
HOOKS="$HERE/knowledge_hooks.py"
[ -f "$CFG" ] || fatal "config missing: $CFG"
[ -f "$CHECK" ] || fatal "check script missing: $CHECK"
[ -f "$HOOKS" ] || fatal "hooks missing: $HOOKS (without them a run has no fence, so it does not start)"

# ── Is the check due on the config's clock? ──────────────────────────────────
# A report-only run and a rehearsal are always started by hand, so they never wait for the hour.
DUE_ARGS=(due --config "$CFG" --state "$STATE_DIR")
[ -n "$AT" ] && DUE_ARGS+=(--at "$AT")
if [ "$NOW" = 1 ] || [ "$MODE" != deliver ]; then DUE_ARGS+=(--force); fi
SEL="$(python3 "$CHECK" "${DUE_ARGS[@]}" 2>>"$LOG")"; RC=$?
if [ $RC -ne 0 ] || ! printf '%s\n' "$SEL" | grep -Eq '^(start|none)[|][0-9]{4}-W[0-9]{2}[|]'; then
  fatal "cannot say what is due (exit $RC): $SEL"
fi
WHAT="${SEL%%|*}"; REST="${SEL#*|}"; WEEK="${REST%%|*}"; WHY="${REST#*|}"
if [ "$WHAT" != start ]; then
  [ "$DRY" = 1 ] && echo "nothing due: week $WEEK, $WHY"
  exit 0
fi

MODEL="$(python3 -c "import json,sys;print((json.load(open(sys.argv[1])).get('knowledge_check') or {}).get('model') or 'sonnet')" "$CFG" 2>/dev/null || echo sonnet)"
ATT="$STATE_DIR/$WEEK.attempts"
N=$(( $(cat "$ATT" 2>/dev/null || echo 0) + 1 ))
DENY="Write,Edit,NotebookEdit,Agent,WebFetch,WebSearch"
KEEP_AWAKE=""
[ -x /usr/bin/caffeinate ] && KEEP_AWAKE="/usr/bin/caffeinate -i -s"

if [ "$DRY" = 1 ]; then
  CALLS="$(python3 "$CHECK" plan --config "$CFG" --week "$WEEK" --print 2>/dev/null | python3 -c "import json,sys;print(len(json.load(sys.stdin)))" 2>/dev/null || echo "?")"
  echo "WOULD RUN  week=$WEEK  mode=$MODE  model=$MODEL  attempt=$N/$MAX_ATTEMPTS"
  echo "  why    : $WHY"
  echo "  calls  : $CALLS planned reads (python3 $CHECK plan --print lists them)"
  echo "  fence  : a copy of $HOOKS in the run folder (only the plan's calls run; the session's own allow list names the tool loader alone)"
  echo "  deny   : $DENY"
  echo "  limit  : ${LIMIT}s"
  echo "  awake  : ${KEEP_AWAKE:-(caffeinate missing: the Mac may sleep mid-run)}"
  echo "  state  : $STATE_DIR"
  exit 0
fi

# ── One run at a time ────────────────────────────────────────────────────────
# launchd never starts a second copy of this job, but a run started by hand is another process. The
# session runs in a process group of its own (run_limited), so it can outlive this script: its group
# id is kept in $LOCK/child. A lock is free only once its holder is gone AND that group is gone. A
# group counts as this job's only while one of its commands names a run folder, so a reused group id
# is never someone's own Claude session.
LOCK="$STATE_DIR/run.lock"
STALE_AFTER=3600
holder_alive() {
  [ -n "$1" ] && kill -0 "$1" 2>/dev/null && ps -o command= -p "$1" 2>/dev/null | grep -q "run_knowledge_check\.sh"
}
child_alive() {
  local g; g="$(cat "$LOCK/child" 2>/dev/null)"
  [ -n "$g" ] && ps -ax -o pgid=,command= 2>/dev/null | awk -v g="$g" '$1 == g' | grep -qF -- "$STATE_DIR/runs/"
}
stop_child() {
  local g i; g="$(cat "$LOCK/child" 2>/dev/null)"
  [ -n "$g" ] && child_alive || return 0
  kill -TERM -- "-$g" 2>/dev/null || return 0
  for i in 1 2 3 4 5 6 7 8 9 10 11 12 13 14 15; do
    kill -0 -- "-$g" 2>/dev/null || return 0
    sleep 1
  done
  kill -KILL -- "-$g" 2>/dev/null
  return 0
}
release() {
  [ "$(cat "$LOCK/pid" 2>/dev/null)" = "$$" ] || return 0
  stop_child
  rm -rf "$LOCK"
}
if ! mkdir "$LOCK" 2>/dev/null; then
  HOLDER="$(cat "$LOCK/pid" 2>/dev/null || echo "")"
  AGE="$(python3 -c "import os,sys,time;print(int(time.time()-os.path.getmtime(sys.argv[1])))" "$LOCK" 2>/dev/null || echo 0)"
  if holder_alive "$HOLDER" || { child_alive && [ "$AGE" -lt "$STALE_AFTER" ]; } \
     || { [ -z "$HOLDER" ] && [ "$AGE" -lt 60 ]; }; then
    log "BUSY  another run holds $LOCK (pid ${HOLDER:-?}, or its session): this one ran nothing"
    echo "BUSY: another run (pid ${HOLDER:-?}) or its session is going; nothing ran. Try again when it ends." >&2
    exit 3
  fi
  if child_alive; then
    log "WARN  stale lock $LOCK: runner pid ${HOLDER:-?} is gone, its session ran on ${AGE}s; ended, lock taken over"
    stop_child
  fi
  rm -rf "$LOCK"
  mkdir "$LOCK" 2>/dev/null || {
    log "BUSY  another run took $LOCK first: this one ran nothing"
    echo "BUSY: another run took the lock; nothing ran." >&2
    exit 3
  }
fi
echo $$ > "$LOCK/pid"
trap release EXIT

# ── No network, no attempt ───────────────────────────────────────────────────
# A Mac that just woke often has no network for a minute. That must not burn one of the week's
# attempts: the next tick looks again. curl itself prints 000 when it cannot connect.
if [ -z "${ZYNKR_GM_KC_CLAUDE:-}" ]; then
  CODE="$(curl -s -m 10 -o /dev/null -w '%{http_code}' https://api.anthropic.com/ 2>/dev/null)"
  if [ "${CODE:-000}" = "000" ]; then
    log "WAIT  week=$WEEK no network (api.anthropic.com did not answer): no attempt counted"
    echo "No network: nothing ran, and no attempt was counted." >&2
    [ "$MODE" = deliver ] && [ "$NOW" = 0 ] && exit 0
    exit 1
  fi
fi

# ── Plan the run ─────────────────────────────────────────────────────────────
# The plan is the fence: plan.json lists every call the session may make, and settings.json points
# the session's hooks at the run folder's own copy of them (hooks.py), so a sync of the skill in the
# middle of a run cannot leave the session with a half-written fence. A plan that cannot be written
# stops the run before Claude starts.
RUN="$STATE_DIR/runs/$WEEK-$(date -u '+%Y%m%dT%H%M%SZ')"
PLAN_ARGS=(plan --config "$CFG" --state "$STATE_DIR" --run "$RUN" --week "$WEEK" --attempt "$N")
[ -n "$AT" ] && PLAN_ARGS+=(--at "$AT")
case "$MODE" in
  report)   PLAN_ARGS+=(--no-deliver) ;;
  rehearse) PLAN_ARGS+=(--rehearse) ;;
esac
PLANNED="$(python3 "$CHECK" "${PLAN_ARGS[@]}" 2>&1)" || fatal "week=$WEEK $PLANNED"
TOOLS="$(python3 -c "import json,sys;print(','.join(json.load(open(sys.argv[1]))['allowed_tools']))" "$RUN/plan.json" 2>/dev/null)"
[ -n "$TOOLS" ] && [ -f "$RUN/settings.json" ] && [ -f "$RUN/hooks.py" ] && [ -f "$RUN/prompt.txt" ] || fatal "week=$WEEK the plan in $RUN is not complete"

# Run a command, ending it and everything it started once LIMIT seconds pass. Killing the whole
# process group also stops the MCP servers the session started. The group's id goes to $LOCK/child for
# the lock's checks, and a SIGINT, SIGTERM or SIGHUP ends the group too (exit code 128 + the signal).
run_limited() {
  ZYNKR_GM_KC_CHILD="$LOCK/child" python3 -c '
import os, signal, subprocess, sys, time
limit, argv = int(sys.argv[1]), sys.argv[2:]
got = []
for s in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):    # first, so no signal finds the default
    signal.signal(s, lambda signum, _frame: got.append(signum))
p = subprocess.Popen(argv, stdin=subprocess.DEVNULL, start_new_session=True)
try:
    with open(os.environ["ZYNKR_GM_KC_CHILD"], "w") as f:
        f.write("%d\n" % p.pid)
except OSError:
    pass
end = time.monotonic() + limit
while not got and time.monotonic() < end:
    try:
        sys.exit(p.wait(timeout=1))
    except subprocess.TimeoutExpired:
        pass
for sig in (signal.SIGTERM, signal.SIGKILL):
    try:
        os.killpg(p.pid, sig)
    except ProcessLookupError:
        break
    try:
        p.wait(timeout=15)
        break
    except subprocess.TimeoutExpired:
        pass
sys.exit(128 + got[0] if got else 124)
' "$LIMIT" $KEEP_AWAKE "$@"
}

# The session starts in the state folder, never in a project: launchd cannot enter ~/Desktop, and a
# project's own settings and instructions have no business in this run. It gets a bare environment
# with the run folder named in it, which is how both hooks find the plan.
#
# WHO LETS A CALL RUN
#   `dontAsk` denies whatever the allow list does not name, and the plan's allow list names the tool
#   loader alone. A planned call runs because the guard hook allows it, call by call. A guard that
#   refuses ends with 2, which blocks the call in every permission mode; a guard that cannot run at
#   all allows nothing, so the call is denied. What still applies in that last case is the owner's
#   own Claude Code settings: a tool they allow for every session stays allowed here.
cd "$STATE_DIR" || fatal "cannot enter $STATE_DIR"
log "START week=$WEEK mode=$MODE attempt=$N/$MAX_ATTEMPTS model=$MODEL limit=${LIMIT}s ($WHY; $PLANNED)"
run_limited /usr/bin/env -i HOME="$HOME" USER="${USER:-$(id -un)}" LOGNAME="${LOGNAME:-$(id -un)}" \
  TMPDIR="${TMPDIR:-/tmp}" LANG="en_US.UTF-8" PATH="$PATH" ZYNKR_GM_KC_RUN="$RUN" \
  "${ZYNKR_GM_KC_CLAUDE:-claude}" -p "$(cat "$RUN/prompt.txt")" --model "$MODEL" --settings "$RUN/settings.json" \
  --allowedTools "$TOOLS" --disallowedTools "$DENY" --permission-mode dontAsk >"$RUN/claude.out" 2>&1
STATUS=$?
[ "$STATUS" -eq 124 ] && log "TIMEOUT week=$WEEK after ${LIMIT}s"
REFUSED="$(grep -c ' REFUSED ' "$RUN/guard.log" 2>/dev/null || true)"
# A rehearsal worked when the guard stopped both the row and the mail, refused nothing else, and the session
# ended cleanly. Its session then reports `status=fail`, since a call it planned never happened (on the
# owner's Mac, the read-back of the row it never wrote): those lines stay in $RUN/claude.out, and the log
# gets the REHEARSAL line alone. Any other rehearsal (a login, a server, a session that made no call, a call
# outside the plan, an exit that was not 0) keeps its session's last lines in the log, each marked
# `rehearsal session:`, so none reads as a real run's status.
BOTH=0
if [ "$MODE" = rehearse ] && grep -q ' MATCHED write ' "$RUN/guard.log" 2>/dev/null \
  && grep -q ' MATCHED mail ' "$RUN/guard.log" 2>/dev/null; then
  BOTH=1
fi
WORKED=0
if [ "$BOTH" -eq 1 ] && [ "$STATUS" -eq 0 ] && [ "${REFUSED:-0}" -eq 0 ]; then WORKED=1; fi
if [ "$MODE" != rehearse ]; then
  tail -n 3 "$RUN/claude.out" 2>/dev/null | cut -c1-300 >> "$LOG"
elif [ "$WORKED" -eq 0 ]; then
  tail -n 3 "$RUN/claude.out" 2>/dev/null | cut -c1-300 | sed 's/^/rehearsal session: /' >> "$LOG"
fi

# ── A report-only run and a rehearsal stamp nothing ──────────────────────────
if [ "$MODE" = report ]; then
  if [ -f "$RUN/report.md" ]; then
    cat "$RUN/report.md"; echo
    log "REPORT week=$WEEK report-only, nothing written or sent (refused calls: ${REFUSED:-0}): $RUN/report.md"
    exit 0
  fi
  log "FAIL  week=$WEEK the report-only run produced no report (claude exit=$STATUS, refused calls: ${REFUSED:-0})"
  echo "The run produced no report. Its folder: $RUN  The log: $LOG" >&2
  exit 1
fi
if [ "$MODE" = rehearse ]; then
  MATCHED="$(grep -c ' MATCHED ' "$RUN/guard.log" 2>/dev/null || true)"
  echo "Rehearsal for $WEEK: nothing was written or sent. What the guard saw of the row and the mail:"
  grep -E ' MATCHED | REFUSED ' "$RUN/guard.log" 2>/dev/null | cut -c1-400
  if [ "$WORKED" -eq 0 ]; then
    if [ "$BOTH" -eq 0 ]; then
      echo "The guard did not stop both the row and the mail: the rehearsal stopped short (claude exit=$STATUS)."
    elif [ "$STATUS" -ne 0 ]; then
      echo "The guard stopped both the row and the mail, but the session did not end cleanly (claude exit=$STATUS)."
    else
      echo "The guard stopped both the row and the mail, and refused ${REFUSED:-0} call(s) outside the plan: see $RUN/guard.log."
    fi
    echo "The session's last lines:"
    tail -n 3 "$RUN/claude.out" 2>/dev/null | cut -c1-300
  fi
  echo "The planned calls: $RUN/delivery.json   The report: $RUN/report.md   The session: $RUN/claude.out"
  log "REHEARSAL week=$WEEK matched=${MATCHED:-0} refused=${REFUSED:-0} (claude exit=$STATUS): $RUN"
  exit 0
fi

# ── Assert the delivery; do not trust the exit code ──────────────────────────
READ="$(python3 -c "import json,sys;r=json.load(open(sys.argv[1]));print('%s|%s|%s' % (r.get('status'), r.get('week'), r.get('line') or r.get('why') or ''))" "$RUN/receipt.json" 2>/dev/null)"
case "$READ" in
  "ok|$WEEK|"*)
    date '+%Y-%m-%dT%H:%M:%S%z' > "$STATE_DIR/$WEEK.done"
    rm -f "$ATT" "$STATE_DIR/$WEEK.gaveup"
    log "OK    week=$WEEK ${READ#*|*|} (claude exit=$STATUS)"
    exit 0 ;;
  "") VERDICT="no receipt (claude exit=$STATUS, refused calls: ${REFUSED:-0})" ;;
  *)  VERDICT="receipt not ok: ${READ#*|*|}" ;;
esac
echo "$N" > "$ATT"
if [ "$N" -ge "$MAX_ATTEMPTS" ]; then
  printf 'gave up after %s attempts: %s\n' "$N" "$VERDICT" > "$STATE_DIR/$WEEK.gaveup"
  log "GIVEUP week=$WEEK attempts=$N: $VERDICT (no further tries this week; the Monday brief will find no row)"
else
  log "FAIL  week=$WEEK attempt=$N/$MAX_ATTEMPTS: $VERDICT (tried again at the next tick inside the window)"
fi
echo "The run did not deliver: $VERDICT. Its folder: $RUN" >&2
exit 1
}
