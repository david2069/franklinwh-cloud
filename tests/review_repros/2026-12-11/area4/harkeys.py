"""Key NAMES only (never values) from the HAR corpus that the redactor leaves unmasked."""
import json, glob, re, sys, collections
from franklinwh_cloud.log_redaction import _redact_secrets, _SECRET_KEY_RE, _SERIAL_KEY_RE, _is_pii_key
pat = re.compile(r"(sn|serial|imei|iccid|imsi|mac|token|pwd|pass|key|ssid|mail|phone|addr|name|lat|lon|ip|user|account|sign)", re.I)
cnt = collections.Counter(); files = 0
def walk(v):
    if isinstance(v, dict):
        for k, x in v.items():
            if isinstance(k, str) and pat.search(k) and x not in (None, "", 0) and not isinstance(x, (dict, list)):
                masked = bool(_SECRET_KEY_RE.search(k) or _is_pii_key(k) or _SERIAL_KEY_RE.match(k))
                if not masked:
                    cnt[(k, type(x).__name__)] += 1
            walk(x)
    elif isinstance(v, list):
        for x in v: walk(x)
    elif isinstance(v, str) and v[:1] in "{[":
        try: walk(json.loads(v))
        except ValueError: pass
for f in glob.glob(sys.argv[1] + "/*.har"):
    try: har = json.load(open(f, encoding="utf-8", errors="replace"))
    except Exception: continue
    files += 1
    for e in har.get("log", {}).get("entries", []):
        for part in (e.get("request", {}).get("postData", {}) or {}).get("text"), (e.get("response", {}).get("content", {}) or {}).get("text"):
            if part and part[:1] in "{[":
                try: walk(json.loads(part))
                except ValueError: pass
        for q in e.get("request", {}).get("queryString", []) or []:
            k = q.get("name", "")
            if pat.search(k) and not (_SECRET_KEY_RE.search(k) or _is_pii_key(k) or _SERIAL_KEY_RE.match(k)):
                cnt[("QUERY:" + k, "str")] += 1
print("files", files)
for (k, t), n in cnt.most_common(90): print(n, k, t)
