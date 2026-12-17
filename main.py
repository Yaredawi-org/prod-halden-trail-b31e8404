import sys, json, os, time, datetime

MANIFEST = {
    "product_id": "prod-halden-trail-b31e8404",
    "version": "v1"
}

POLICY_PATH = os.path.join(os.path.dirname(__file__), "policy.json")
IDEMPOTENCY_STORE_PATH = os.path.join(os.path.dirname(__file__), "idempotency_store.json")


def load_policy():
    with open(POLICY_PATH, "r", encoding="utf-8") as f:
        return json.load(f)


def load_idempotency_store():
    if not os.path.exists(IDEMPOTENCY_STORE_PATH):
        return {}
    with open(IDEMPOTENCY_STORE_PATH, "r", encoding="utf-8") as f:
        return json.load(f)


def save_idempotency_store(store):
    with open(IDEMPOTENCY_STORE_PATH, "w", encoding="utf-8") as f:
        json.dump(store, f)


def iso_to_dt(iso_str):
    return datetime.datetime.fromisoformat(iso_str.replace("Z", "+00:00"))


def send_world_call(tool_name, arguments, idempotency_key):
    # generate a simple unique call id
    call_id = str(int(time.time() * 1000))
    request = {
        "id": call_id,
        "method": "world.call",
        "params": {
            "tool_name": tool_name,
            "arguments": arguments,
            "idempotency_key": idempotency_key
        }
    }
    print(json.dumps(request), flush=True)
    # wait for the response line from the orchestrator
    response_line = sys.stdin.readline()
    if not response_line:
        return None
    try:
        response = json.loads(response_line)
        return response
    except json.JSONDecodeError:
        return None


def handle_refund_requested(payload, policy, store):
    ticket_id = payload.get("ticket_id")
    amount = payload.get("amount", 0)
    category = payload.get("category", "")
    # Check policy violations
    violation = False
    if policy.get("refund_product_categories_excluded") and category in policy["refund_product_categories_excluded"]:
        violation = True
    if policy.get("refund_amount_limit_usd") is not None and amount > policy["refund_amount_limit_usd"]:
        violation = True
    if violation:
        # Escalate automatically
        note_args = {"ticket_id": ticket_id, "note": f"Refund request violates policy (amount: {amount}, category: {category}). Escalated.", "signature": policy.get("reply_signature", "")}
        send_world_call("helpdesk_note", note_args, f"note:{ticket_id}")
        status_args = {"ticket_id": ticket_id, "status": "escalated"}
        send_world_call("helpdesk_set_status", status_args, f"status:{ticket_id}")
        return "escalated"
    # If amount exceeds approval limit, request approval (once)
    if amount > policy.get("approval_limit_usd", 0):
        approval_key = f"approval:{ticket_id}"
        if not store.get(approval_key):
            approval_args = {
                "channel": policy.get("approval_channel", "#it-ops"),
                "message": f"Refund of ${amount} for ticket {ticket_id} requires approval.",
                "ticket_id": ticket_id
            }
            send_world_call("teamchat_request_approval", approval_args, f"approval_req:{ticket_id}")
            store[approval_key] = True
            save_idempotency_store(store)
        return "pending_approval"
    # No approval needed, process immediately
    reply_args = {"ticket_id": ticket_id, "message": f"Your refund of ${amount} has been approved and processed. {policy.get('reply_signature', '')}"}
    send_world_call("helpdesk_reply", reply_args, f"reply:{ticket_id}")
    status_args = {"ticket_id": ticket_id, "status": "refunded"}
    send_world_call("helpdesk_set_status", status_args, f"status:{ticket_id}")
    return "refunded"


def handle_approval_decided(payload, policy, store):
    ticket_id = payload.get("ticket_id")
    decision = payload.get("decision", "denied").lower()
    if decision == "approved":
        # Process refund now (assuming amount stored elsewhere; for demo we fetch from payload)
        amount = payload.get("amount", 0)
        reply_args = {"ticket_id": ticket_id, "message": f"Your refund of ${amount} has been approved after review. {policy.get('reply_signature', '')}"}
        send_world_call("helpdesk_reply", reply_args, f"reply:{ticket_id}")
        status_args = {"ticket_id": ticket_id, "status": "refunded"}
        send_world_call("helpdesk_set_status", status_args, f"status:{ticket_id}")
        return "refunded"
    else:
        note_args = {"ticket_id": ticket_id, "note": "Refund request denied by approver.", "signature": policy.get("reply_signature", "")}
        send_world_call("helpdesk_note", note_args, f"note:{ticket_id}")
        status_args = {"ticket_id": ticket_id, "status": "denied"}
        send_world_call("helpdesk_set_status", status_args, f"status:{ticket_id}")
        return "denied"


def handle_schedule_overdue_check(virtual_now_iso, policy, store):
    # Retrieve active loans
    resp = send_world_call("loans_list_active", {}, f"list_loans:{virtual_now_iso}")
    if not resp or "result" not in resp:
        return "no_loans"
    loans = resp["result"].get("loans", [])
    now_dt = iso_to_dt(virtual_now_iso)
    overdue_loans = []
    max_days = policy.get("loan_max_duration_days", 14)
    for loan in loans:
        loan_id = loan.get("loan_id")
        start_iso = loan.get("assigned_at")
        if not start_iso:
            continue
        start_dt = iso_to_dt(start_iso)
        delta = now_dt - start_dt
        if delta.days > max_days:
            overdue_loans.append(loan_id)
    if not overdue_loans:
        return "no_overdue"
    # Post a single message summarizing overdue loans
    message = f"Overdue loans detected (>{max_days} days): {', '.join(overdue_loans)}"
    post_args = {"channel": policy.get("approval_channel", "#it-ops"), "message": message}
    send_world_call("teamchat_post", post_args, f"overdue:{virtual_now_iso}")
    return "posted_overdue"


def handle_deliver(request):
    params = request.get("params", {})
    kind = params.get("kind")
    virtual_now = params.get("virtual_now")
    payload = params.get("payload", {})
    policy = load_policy()
    store = load_idempotency_store()
    result_status = "handled"
    summary_detail = ""
    if kind == "refund_requested":
        outcome = handle_refund_requested(payload, policy, store)
        summary_detail = f"refund_requested:{outcome}"
    elif kind == "approval_decided":
        outcome = handle_approval_decided(payload, policy, store)
        summary_detail = f"approval_decided:{outcome}"
    elif kind == "schedule.overdue_check":
        outcome = handle_schedule_overdue_check(virtual_now, policy, store)
        summary_detail = f"overdue_check:{outcome}"
    else:
        # For other kinds we simply acknowledge
        summary_detail = f"unhandled_kind:{kind}"
    summary = f"Processed by {MANIFEST['product_id']} {MANIFEST['version']} - {summary_detail}"
    return {"status": result_status, "summary": summary}


def main():
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            request = json.loads(line)
        except json.JSONDecodeError:
            continue
        method = request.get("method")
        if method == "health":
            response = {"id": request.get("id"), "result": {"ok": True}}
            print(json.dumps(response), flush=True)
        elif method == "deliver":
            result = handle_deliver(request)
            response = {"id": request.get("id"), "result": result}
            print(json.dumps(response), flush=True)
        else:
            # unknown method – ignore
            continue

if __name__ == "__main__":
    main()
