"""Bound incoming mutation request bodies, including chunked transfers."""
from starlette.responses import JSONResponse


class RequestBodyLimit:
    def __init__(self, app, max_bytes=16384):
        self.app = app
        self.max_bytes = max_bytes

    async def __call__(self, scope, receive, send):
        if scope['type'] != 'http':
            return await self.app(scope, receive, send)
        lengths = [v for k, v in scope.get('headers', ()) if k.lower() == b'content-length']
        transfer_encodings = [v for k, v in scope.get('headers', ()) if k.lower() == b'transfer-encoding']
        # Different intermediaries can disagree on framing when both headers
        # are present; reject rather than choose one. The edge must enforce
        # this too, before forwarding to the ASGI server.
        if lengths and transfer_encodings:
            return await JSONResponse({'detail': 'Invalid request'}, status_code=400)(scope, receive, send)
        if len(lengths) > 1 or (lengths and (not lengths[0].isdigit() or len(lengths[0]) > 18)):
            return await JSONResponse({'detail': 'Invalid request'}, status_code=400)(scope, receive, send)
        if scope['method'] not in ('POST', 'PUT', 'PATCH'):
            return await self.app(scope, receive, send)
        if lengths and int(lengths[0]) > self.max_bytes:
            return await JSONResponse({'detail': 'Request body too large'}, status_code=413)(scope, receive, send)
        chunks = []
        total = 0
        while True:
            message = await receive()
            if message['type'] == 'http.disconnect':
                return
            if message['type'] != 'http.request':
                continue
            chunk = message.get('body', b'')
            total += len(chunk)
            if total > self.max_bytes:
                return await JSONResponse({'detail': 'Request body too large'}, status_code=413)(scope, receive, send)
            chunks.append(chunk)
            if not message.get('more_body', False):
                break
        if lengths and total != int(lengths[0]):
            return await JSONResponse({'detail': 'Invalid request'}, status_code=400)(scope, receive, send)
        body = b''.join(chunks)
        delivered = False

        async def replay_receive():
            nonlocal delivered
            if not delivered:
                delivered = True
                return {'type': 'http.request', 'body': body, 'more_body': False}
            return await receive()

        await self.app(scope, replay_receive, send)
