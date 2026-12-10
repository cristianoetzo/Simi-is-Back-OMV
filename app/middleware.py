"""Middleware per autenticazione JWT e validazione."""

from fastapi import Request, HTTPException, status
from starlette.middleware.base import BaseHTTPMiddleware
import json

from .security import get_user_from_jwt


class JWTAuthMiddleware(BaseHTTPMiddleware):
    """
    Middleware che protegge gli endpoint admin con JWT.
    
    Gli endpoint sotto /api/admin/* richiedono un token JWT valido.
    """
    
    def __init__(self, app, *args, **kwargs):
        super().__init__(app, *args, **kwargs)
        self.admin_paths = ["/api/admin/"]  # Tutti i route admin
    
    async def dispatch(self, request: Request, call_next):
        path = request.url.path
        
        # Salta se non è un endpoint admin
        if not any(path.startswith(p) for p in self.admin_paths):
            return await call_next(request)
        
        # Ottieni token dal header Authorization
        auth_header = request.headers.get("Authorization", "")
        
        if not auth_header:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Manca header Authorization. Formato richiesto: Bearer <token>",
                headers={"WWW-Authenticate": "Bearer"},
            )
        
        # Estrai token (formato: "Bearer <token>")
        parts = auth_header.split()
        if len(parts) != 2 or parts[0].lower() != "bearer":
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Formato Authorization non valido. Usa: Bearer <token>",
            )
        
        token = parts[1]
        
        # Verifica token JWT
        user_info = get_user_from_jwt(token)
        
        if not user_info:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Token non valido o scaduto. Esegui login per ottenere un nuovo token.",
                headers={"WWW-Authenticate": "Bearer"},
            )
        
        # Aggiungi informazioni utente alle request successive
        request.state.current_user = user_info
        
        return await call_next(request)


class CORSMiddleware:
    """Middleware per gestire CORS (Cross-Origin Resource Sharing)."""
    
    def __init__(self, app):
        self.app = app
    
    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        
        response = await self.app(scope, receive, send)
        
        # Aggiungi headers CORS
        response.headers["Access-Control-Allow-Origin"] = "*"  # Limita a domini specifici in produzione
        response.headers["Access-Control-Allow-Methods"] = "GET, POST, PUT, DELETE, OPTIONS"
        response.headers["Access-Control-Allow-Headers"] = "Content-Type, Authorization"
        
        return response


class RequestLogger:
    """Middleware per logging delle richieste."""
    
    def __init__(self, app):
        self.app = app
    
    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        
        async def send_wrapper(message):
            if message["type"] == "http.response.start":
                status_code = message["status"]
                # Log richiesta (in produzione usare logging library)
                print(f"[{message['headers'][0][1]}] {scope['method']} {scope['path']} - Status: {status_code}")
            
            await send(message)
        
        return await self.app(scope, receive, send_wrapper)
