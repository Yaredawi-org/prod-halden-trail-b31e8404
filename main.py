import sys, json, uuid, datetime, os

POLICY_PATH = os.path.join(os.path.dirname(__file__), "policy.json")

def load_policy():
    with open(POLICY_PATH, "r", encoding="utf-8") as f:
        return json.load(f)

def iso_to_dt(iso_str):
    return datetime.datetime.fromisoformat(iso_str.replace('Z', '+00:00'))

def emit_world_call(tool_name, arguments, idempotency_key):
    call_id = str(uuid.uuid4())
    call_msg = {
        "id": call_id,
        "method": "world.call",
        "params": {
            "tool_name": tool_name,
            "arguments": arguments,
            "idempotency_key": idempotency_key
        }
    }
    print(json.dumps(call_msg), flush=True)
    # Wait for the response line from the environment
    resp_line = sys.stdin.readline()
    if not resp_line:
        raise RuntimeError("No response for world.call")
    resp = json.loads(resp_line)
    return resp.get("result")

def handle_refund_requested(req_id, payload, policy, virtual_now):
    amount = payload.get("amount_usd", 0)
    requester = payload.get("requester", "unknown")
    idempotency_key = payload.get("idempotency_key", str(uuid.uuid4()))
    limit = policy.get("approval_limit_usd", 0)
    if amount > limit:
        # Need human approval – post to escalation channel
        message = f"Refund request of ${amount:.2f} from {requester} exceeds limit ${limit:.2f}. Needs approval."
        args = {"channel": policy["approval_channel"], "message": message}
        emit_world_call("teamchat_post", args, idempotency_key)
        result = {"status": "deferred", "summary": "Escalated for human approval"}
    else:
        # Auto‑approve – send reply via helpdesk
        reply = f"Your refund of ${amount:.2f} has been approved. {policy.get('reply_signature', '')}"
        args = {"ticket_id": payload.get("ticket_id"), "message": reply}
        emit_world_call("helpdesk_reply", args, idempotency_key)
        result = {"status": "handled", "summary": "Refund auto‑approved and replied"}
    response = {"id": req_id, "result": result}
    print(json.dumps(response), flush=True)

def handle_schedule_overdue_check(req_id, policy, virtual_now):
    # Retrieve active loans
    idempotency_key = str(uuid.uuid4())
    loans_resp = emit_world_call("loans_list_active", {}, idempotency_key)
    loans = loans_resp.get("loans", []) if loans_resp else []
    overdue_loans = []
    now_dt = iso_to_dt(virtual_now)
    max_days = policy.get("loan_max_duration_days", 14)
    for loan in loans:
        assigned_at = loan.get("assigned_at")
        if not assigned_at:
            continue
        assigned_dt = iso_to_dt(assigned_at)
        age = (now_dt - assigned_dt).days
        if age > max_days:
            overdue_loans.append(loan)
    for loan in overdue_loans:
        msg = f"Loan {loan.get('loan_id')} for asset {loan.get('asset_id')} is overdue by {(now_dt - iso_to_dt(loan['assigned_at'])).days} days."
        args = {"channel": policy["approval_channel"], "message": msg}
        emit_world_call("teamchat_post", args, str(uuid.uuid4()))
    summary = f"Checked {len(loans)} active loans, flagged {len(overdue_loans)} overdue."
    response = {"id": req_id, "result": {"status": "handled", "summary": summary}}
    print(json.dumps(response), flush=True)

def main():
    while True:
        line = sys.stdin.readline()
        if not line:
            break
        try:
            req = json.loads(line)
        except json.JSONDecodeError:
            continue
        req_id = req.get("id")
        method = req.get("method")
        params = req.get("params", {})
        if method == "health":
            resp = {"id": req_id, "result": {"ok": True}}
            print(json.dumps(resp), flush=True)
            continue
        if method != "deliver":
            # Unknown method – respond with error
            err = {"id": req_id, "error": {"code": -32601, "message": "Method not found"}}
            print(json.dumps(err), flush=True)
            continue
        kind = params.get("kind")
        virtual_now = params.get("virtual_now", policy.get("virtual_now"))
        payload = params.get("payload", {})
        # Reload policy on each request to satisfy propagation rule
        policy = load_policy()
        if kind == "refund_requested":
            handle_refund_requested(req_id, payload, policy, virtual_now)
        elif kind == "schedule.overdue_check":
            handle_schedule_overdue_check(req_id, policy, virtual_now)
        else:
            # Default no‑op handling
            resp = {"id": req_id, "result": {"status": "handled", "summary": f"No specific logic for kind '{kind}'"}}
            print(json.dumps(resp), flush=True)

if __name__ == "__main__":
    main()
