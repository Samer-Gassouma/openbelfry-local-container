"""Single-origin runtime shim for the OpenBelfry local container.

The upstream onboarding service expects belfry.<domain> (the console host) and
pass.<domain> (the public host) to be different hosts. In this local container
everything is served from one origin (http://127.0.0.1:8180), so CONSOLE_URL is set
to the public URL to make /connect/authorize and /apps work.

When the request Host matches CONSOLE_URL, upstream console.map_host rewrites every
path that is not on its allow-list by prefixing /console -- including /health,
which would turn GET /health into /console/health (404). This shim keeps /health
on the real health route while leaving every other mapping untouched.

No upstream source files are modified; this only wraps the function at runtime in
the uvicorn process (enabled by BELFRY_LOCAL_UVICORN_SHIM=1).
"""

import os

if os.environ.get("BELFRY_LOCAL_UVICORN_SHIM") == "1":
    try:
        from belfry_onboarding import console as _console

        if not getattr(_console.map_host, "_belfry_local_health_passthrough", False):
            _original_map_host = _console.map_host

            def _map_host(request):
                if request.scope.get("path") == "/health":
                    return None
                return _original_map_host(request)

            _map_host._belfry_local_health_passthrough = True
            _console.map_host = _map_host
    except Exception:
        # Never prevent the service from starting because of the shim.
        pass
