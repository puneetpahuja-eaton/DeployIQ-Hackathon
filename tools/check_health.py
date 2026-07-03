import json
import urllib.request

url = "http://127.0.0.1:8090/api/health"
out_path = r"c:\Puneet\Eaton\Project\Persues_H03\cps-dim-rtos-panelboard\deployiq-agent-dashboard\tools\health_out.json"

with urllib.request.urlopen(url, timeout=20) as resp:
    data = json.loads(resp.read().decode("utf-8"))

with open(out_path, "w", encoding="utf-8") as f:
    json.dump(data, f, indent=2)

print("wrote", out_path)
