# Fix R3-S5: Trusted proxy list for X-Forwarded-For

**Issue ID:** R3-S5  
**Branch:** `fix/trusted-proxy-xff`

## Fix

`SAGE_TRUSTED_PROXY_IPS` (default `127.0.0.1,::1`). XFF honored only when `request.client.host` is in that set.

## Verify

```bash
$env:PYTHONPATH = "src"
python -m pytest tests/test_client_ip.py -q
```

## Definition of done

- [ ] Untrusted peer ignores spoofed XFF
- [ ] Loopback proxy honors XFF first hop
- [ ] `test_client_ip.py` passes
