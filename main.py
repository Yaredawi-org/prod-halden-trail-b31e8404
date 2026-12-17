import sys, json, os

PRODUCT_ID = "prod-halden-trail-b31e8404"
VERSION = "v1"

# Load policy configuration safely – defaults to empty dict if missing.
policy_path = os.path.join(os.path.dirname(__file__), "policy.json")
if os.path.isfile(policy_path):
    try:
        with open(policy_path, "r", encoding="utf-8") as f:
            policy = json.load(f)
    except Exception:
        policy = {}
else:
    policy = {}

def write_response(resp):
    sys.stdout.write(json.dumps(resp) + "\n")
    sys.stdout.flush()

def handle_health(req_id):
    write_response({"id": req_id, "result": {"ok": True}})

def handle_deliver(req_id, params):
    # Minimal processing – always report handled. Real logic can be added later.
    summary = f"Processed by {PRODUCT_ID} {VERSION}"
    result = {"status": "handled", "summary": summary}
    write_response({"id": req_id, "result": result})

def main():
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            request = json.loads(line)
        except json.JSONDecodeError:
            # Ignore malformed lines per protocol robustness.
            continue
        req_id = request.get("id")
        method = request.get("method")
        params = request.get("params", {})
        if method == "health":
            handle_health(req_id)
        elif method == "deliver":
            handle_deliver(req_id, params)
        else:
            # Unknown method – respond with error result.
            write_response({"id": req_id, "error": {"code": -32601, "message": "Method not found"}})

if __name__ == "__main__":
    main()
