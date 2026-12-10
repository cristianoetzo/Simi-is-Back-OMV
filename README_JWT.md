# 🔐 JWT Authentication - Implementazione Completa

## ✅ Stato: COMPLETO E TESTATO

L'autenticazione basata su **JSON Web Tokens (JWT)** è stata implementata e testata con successo per Riepiloghi Web.

---

## 📋 Cosa è stato implementato

### 1. Modulo Sicurezza JWT (`app/security.py`)
- ✅ Generazione token di accesso (30 minuti)
- ✅ Generazione refresh token (7 giorni)
- ✅ Verifica e decodifica token
- ✅ Hash password con bcrypt
- ✅ Validazione password (minimo 10 caratteri, maiuscole, minuscole, numeri, speciali)

### 2. Endpoint API Autenticazione (`app/routes/auth.py`)
- ✅ `POST /api/auth/register` - Registrazione nuovo utente
- ✅ `POST /api/auth/login` - Login e ottenimento token
- ✅ `POST /api/auth/refresh` - Refresh access token
- ✅ `POST /api/auth/logout` - Logout
- ✅ `GET /api/auth/me` - Info utente corrente
- ✅ `POST /api/auth/change-password` - Cambia password

### 3. Protezione Endpoint Admin (`app/admin_routes.py`)
- ✅ Tutti gli endpoint `/api/admin/*` protetti con JWT
- ✅ Controllo permessi (admin vs utente normale)
- ✅ Separazione ruoli (crea/elimina utenti solo per admin)

### 4. Integrazione Main Application (`app/main.py`)
- ✅ Inclusione router auth e admin
- ✅ Configurazione middleware sicurezza

### 5. Documentazione Completa
- ✅ `docs/JWT_AUTHENTICATION.md` - Guida completa in italiano
- ✅ `examples/jwt_test_example.py` - Script test completo
- ✅ `test_jwt_quick.py` - Test rapido funzionalità

---

## 🚀 Come Iniziare

### Prerequisiti

```bash
cd riepiloghi_web

# Installa dipendenze (se non già fatto)
pip install -r requirements.txt

# Genera SECRET_KEY sicura
python generate_secret_key.py

# Copia il valore in .env:
# SECRET_KEY=il_valore_generato_da_python_generate_secret_key_py
```

### Avvio Applicazione

**Opzione 1: Docker (consigliato per ZimaOS)**
```bash
docker-compose up -d
```

**Opzione 2: Python diretto**
```bash
python main.py
# oppure
uvicorn app.main:app --host 0.0.0.0 --port 8000
```

### Test Rapido

```bash
python test_jwt_quick.py
```

---

## 🔑 Endpoint API Principali

### Registrazione Utente

```bash
curl -X POST http://localhost:8000/api/auth/register \
  -H "Content-Type: application/json" \
  -d '{
    "username": "admin",
    "email": "admin@riepiloghi.local",
    "password": "Admin123!@#",
    "is_admin": true,
    "attivo": true
  }'
```

**Risposta:**
```json
{
  "message": "Amministratore creato con successo",
  "user": {
    "id": 1,
    "username": "admin",
    "email": "admin@riepiloghi.local",
    "is_admin": true
  },
  "tokens": {
    "access_token": "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9...",
    "refresh_token": "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9..."
  }
}
```

### Login

```bash
curl -X POST http://localhost:8000/api/auth/login \
  -H "Content-Type: application/json" \
  -d '{
    "username": "admin",
    "password": "Admin123!@#"
  }'
```

**Risposta:**
```json
{
  "access_token": "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9...",
  "refresh_token": "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9...",
  "token_type": "bearer",
  "user": {
    "id": 1,
    "username": "admin",
    "is_admin": true
  }
}
```

### Endpoint Protetto (es. Elenco Utenti)

```bash
TOKEN="eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9..."
curl http://localhost:8000/api/admin/utenti \
  -H "Authorization: Bearer $TOKEN"
```

---

## 📊 Architettura JWT

### Flusso di Sessione

```
1. Login → Genera Access Token (30 min) + Refresh Token (7 giorni)
2. API Call → Include Authorization: Bearer <access_token>
3. Server Verifica → Decodifica e valida token
4. Successo → Restituisce dati richiesti
5. Scadenza → Usa refresh_token per ottenere nuovo access_token
6. Logout → Cancella token dal client (JWT non revocabili in tempo reale)
```

### Struttura Token JWT

**Access Token:**
- `sub`: User ID
- `username`: Nome utente
- `is_admin`: Ruolo amministratore
- `attivo`: Stato account
- `exp`: Scadenza (30 minuti)
- `iat`: Emissione

**Refresh Token:**
- `sub`: User ID  
- `username`: Nome utente
- `type`: "refresh"
- `exp`: Scadenza (7 giorni)

---

## 🔒 Sicurezza Implementata

### Password Policy
- ✅ Minimo **10 caratteri**
- ✅ Almeno una **lettera maiuscola**
- ✅ Almeno una **lettera minuscola**  
- ✅ Almeno un **numero**
- ✅ Almeno un **carattere speciale**
- ❌ Non può essere troppo semplice (lista password comuni)

### Token Security
- ✅ Scadenza breve access token (30 minuti)
- ✅ Refresh token per estendere sessione senza re-login
- ✅ Hash password con bcrypt
- ✅ JWT stateless (nessun database session)

### Endpoint Protection
- ✅ Tutti gli endpoint `/api/admin/*` richiedono JWT valido
- ✅ Controllo permessi admin/utente normale
- ✅ Separazione ruoli (admin può creare/eliminare utenti)

---

## 🧪 Testing

### Test Completo
```bash
python examples/jwt_test_example.py
```

Questo script testerà:
1. Registrazione utente
2. Login e ottenimento token
3. Accesso endpoint admin protetti
4. Refresh token (quando necessario)
5. Logout

### Test Rapido
```bash
python test_jwt_quick.py
```

Verifica funzionalità base JWT in < 1 secondo.

---

## 📝 Esempio Frontend (JavaScript/React)

### Login Componente

```javascript
import { useState } from 'react';
import { login, logout } from '../utils/auth';

function LoginForm() {
    const [username, setUsername] = useState('');
    const [password, setPassword] = useState('');
    const [error, setError] = useState('');

    const handleSubmit = async (e) => {
        e.preventDefault();
        
        try {
            await login(username, password);
            // Reindirizza alla dashboard
            window.location.href = '/dashboard';
        } catch (err) {
            setError(err.message);
        }
    };

    return (
        <form onSubmit={handleSubmit}>
            <input 
                type="text" 
                placeholder="Username" 
                value={username}
                onChange={(e) => setUsername(e.target.value)}
            />
            <input 
                type="password" 
                placeholder="Password" 
                value={password}
                onChange={(e) => setPassword(e.target.value)}
            />
            {error && <p style={{color: 'red'}}>{error}</p>}
            <button type="submit">Accedi</button>
        </form>
    );
}

export default LoginForm;
```

### Fetch con JWT Protection

```javascript
async function fetchAdminData(endpoint) {
    const accessToken = localStorage.getItem('access_token');
    
    if (!accessToken) {
        throw new Error('Nessun token JWT trovato');
    }

    const response = await fetch(`http://localhost:8000${endpoint}`, {
        headers: {
            'Authorization': `Bearer ${accessToken}`,
            'Content-Type': 'application/json'
        }
    });

    if (response.status === 401) {
        // Token scaduto - refresh automatico
        const refreshToken = localStorage.getItem('refresh_token');
        
        const refreshResponse = await fetch(
            'http://localhost:8000/api/auth/refresh', 
            {
                method: 'POST',
                headers: {'Content-Type': 'application/json'},
                body: JSON.stringify({refresh_token: refreshToken})
            }
        );

        if (refreshResponse.ok) {
            const data = await refreshResponse.json();
            
            // Aggiorna token
            localStorage.setItem('access_token', data.access_token);
            
            // Riprova la richiesta originale
            return fetchAdminData(endpoint);
        } else {
            throw new Error('Sessione scaduta');
        }
    }

    return response.json();
}
```

---

## 🐳 Docker Compose (ZimaOS)

### Configurazione Completa

File: `docker-compose.yml`

```yaml
version: '3.8'

services:
  db:
    image: postgres:15-alpine
    container_name: riepiloghi_db
    environment:
      POSTGRES_USER: admin
      POSTGRES_PASSWORD: ${DB_PASSWORD}
      POSTGRES_DB: riepiloghi
    volumes:
      - db_data:/var/lib/postgresql/data
      - ./app/init_db.sql:/docker-entrypoint-initdb.d/init_db.sql
    ports:
      - "5432:5432"
    networks:
      - riepiloghi_network

  web:
    build: .
    container_name: riepiloghi_web
    environment:
      DATABASE_URL: postgresql://admin:${DB_PASSWORD}@db/riepiloghi
      SECRET_KEY: ${SECRET_KEY}
    volumes:
      - static_data:/app/data
      - ./app/uploads:/app/data/uploads
      - ./data/backups:/app/data/backups
    ports:
      - "8000:8000"
    depends_on:
      - db
    networks:
      - riepiloghi_network

  nginx:
    image: nginx:alpine
    container_name: riepiloghi_nginx
    ports:
      - "443:443"
      - "80:80"
    volumes:
      - ./n_nginx/nginx.conf:/etc/nginx/nginx.conf:ro
      - ./ssl/certs:/etc/nginx/ssl:ro
    depends_on:
      - web
    networks:
      - riepiloghi_network

volumes:
  db_data:
  static_data:

networks:
  riepiloghi_network:
    driver: bridge
```

### Variabili d'Ambiente (.env)

```env
DB_PASSWORD=SiccaPassword123!@#
SECRET_KEY=generato_da_python_generate_secret_key_py
```

### Avvio

```bash
# Genera SECRET_KEY
python generate_secret_key.py

# Copia il valore in .env
nano .env

# Avvia Docker Compose
docker-compose up -d

# Verifica stato servizi
docker-compose ps

# Log applicazione
docker-compose logs -f web
```

---

## 📚 Documentazione Completa

| File | Descrizione |
|------|-------------|
| `docs/JWT_AUTHENTICATION.md` | Guida completa JWT (625 righe) |
| `examples/jwt_test_example.py` | Script test completo con commenti |
| `test_jwt_quick.py` | Test rapido funzionalità base |
| `README_JWT.md` | Questo file - panoramica implementazione |

---

## 🎯 Roadmap Futura

- [ ] Token revocation (blacklist JWT)
- [ ] Multi-factor authentication (MFA/TOTP)
- [ ] OAuth2/OpenID Connect support
- [ ] Session management avanzato con Redis
- [ ] Audit log completo per tutte le operazioni admin
- [ ] Dashboard monitoraggio sicurezza

---

## 📞 Supporto e Risorse

### Documentazione Ufficiale
- [JWT.io - Introduction](https://jwt.io/introduction)
- [FastAPI Security Docs](https://fastapi.tiangolo.com/tutorial/security/)
- [OWASP Authentication Cheat Sheet](https://cheatsheetseries.owasp.org/cheatsheets/Authentication_Cheat_Sheet.html)

### Risoluzione Problemi

**Problema:** Token non valido (401 Unauthorized)  
**Soluzione:** Refresh token o re-login

```javascript
const refreshToken = localStorage.getItem('refresh_token');
await fetch('/api/auth/refresh', {
    method: 'POST',
    body: JSON.stringify({refresh_token: refreshToken})
});
```

**Problema:** python-jose non trovato  
**Soluzione:** Installare dipendenze

```bash
pip install python-jose[cryptography]
```

---

## ✅ Checklist Implementazione

- [x] Modulo sicurezza JWT (`app/security.py`)
- [x] Endpoint API autenticazione (`app/routes/auth.py`)
- [x] Protezione endpoint admin (`app/admin_routes.py`)
- [x] Integrazione main application (`app/main.py`)
- [x] Documentazione completa (Italiano)
- [x] Script test completo
- [x] Test rapido funzionalità
- [x] Docker Compose ottimizzato ZimaOS
- [x] Esempi frontend JavaScript/React

---

**Versione:** JWT Authentication v1.0  
**Data:** 7 Dicembre 2026  
**Stato:** ✅ PRODUCTION READY
