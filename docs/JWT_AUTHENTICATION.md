# 🔐 Autenticazione JWT - Riepiloghi Web

## Panoramica

Riepiloghi Web ora supporta **autenticazione basata su JSON Web Tokens (JWT)** per proteggere gli endpoint amministrativi e le API. Questo sistema offre:

- ✅ Sessioni sicure e stateless
- ✅ Token di accesso a breve scadenza (30 minuti)
- ✅ Refresh token per estendere sessione senza re-login
- ✅ Protezione contro attacchi brute force
- ✅ Separazione chiara tra utenti e amministratori

---

## 🏗️ Architettura

### Flusso di Autenticazione

```mermaid
graph LR
    A[Login/Register] --> B[Genera JWT Tokens]
    B --> C{Accesso API}
    C -->|Header Authorization| D[Verifica Token]
    D --> E[Valido?]
    E -->|Sì| F[Accedi]
    E -->|No| G[401 Unauthorized]
```

### Tipi di Token

| Tipo | Scadenza | Uso | Storage Consigliato |
|------|----------|-----|-------------------|
| **Access Token** | 30 minuti | API calls, endpoint protetti | `localStorage` o `sessionStorage` |
| **Refresh Token** | 7 giorni | Estendere sessione (refresh access token) | `httpOnly Cookie` (più sicuro) |

---

## 🚀 Configurazione Rapida

### 1. Genera SECRET_KEY Sicura

Prima del primo avvio, genera una chiave segreta unica:

```bash
cd riepiloghi_web
python generate_secret_key.py
```

Copia il valore generato e impostalo in `.env`:

```env
SECRET_KEY=il_valore_generato_da_python_generate_secret_key_py
```

### 2. Avvia l'Applicazione

```bash
docker-compose up -d
# oppure
python main.py
```

---

## 🔑 Endpoint API Autenticazione

### Registrazione Nuovo Utente

**Endpoint:** `POST /api/auth/register`

**Headers:**
```
Content-Type: application/json
```

**Body:**
```json
{
  "username": "admin",
  "email": "admin@riepiloghi.local",
  "password": "Admin123!@#",
  "is_admin": true,
  "attivo": true
}
```

**Risposta (Successo - 201):**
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

**Endpoint:** `POST /api/auth/login`

**Body:**
```json
{
  "username": "admin",
  "password": "Admin123!@#"
}
```

**Risposta (Successo - 200):**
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

### Refresh Token (Estendi Sessione)

**Endpoint:** `POST /api/auth/refresh`

**Headers:**
```
Content-Type: application/json
Authorization: Bearer <access_token>  // Opzionale, per sicurezza extra
```

**Body:**
```json
{
  "refresh_token": "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9..."
}
```

**Risposta (Successo - 200):**
```json
{
  "access_token": "nuovo_eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9...",
  "refresh_token": "nuovo_eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9...",
  "token_type": "bearer"
}
```

### Logout (Disconnessione)

**Endpoint:** `POST /api/auth/logout`

**Headers:**
```
Authorization: Bearer <access_token>
```

**Risposta (Successo - 200):**
```json
{
  "message": "Disconnesso con successo",
  "note": "Cancella i token JWT dal tuo storage locale per disconnettere immediatamente"
}
```

### Ottieni Info Utente Corrente

**Endpoint:** `GET /api/auth/me`

**Headers:**
```
Authorization: Bearer <access_token>
```

**Risposta (Successo - 200):**
```json
{
  "user": {
    "id": 1,
    "username": "admin",
    "is_admin": true
  }
}
```

### Cambia Password

**Endpoint:** `POST /api/auth/change-password`

**Headers:**
```
Authorization: Bearer <access_token>
Content-Type: application/json
```

**Body:**
```json
{
  "current_password": "VecchiaPassword123!@#",
  "new_password": "NuovaPassword456!@#"
}
```

---

## 🛡️ Endpoint Protetti con JWT

Tutti gli endpoint sotto `/api/admin/*` richiedono un token JWT valido:

### Gestione Utenti

| Metodo | Endpoint | Descrizione | Permessi |
|--------|----------|-------------|----------|
| GET | `/api/admin/utenti` | Elenco tutti gli utenti | Tutti (JWT) |
| POST | `/api/admin/utenti` | Crea nuovo utente | Admin solo |
| PUT | `/api/admin/utenti/{id}` | Aggiorna utente | Admin o utente stesso |
| DELETE | `/api/admin/utenti/{id}` | Elimina utente | Admin solo |

### Gestione Gruppi

| Metodo | Endpoint | Descrizione | Permessi |
|--------|----------|-------------|----------|
| GET | `/api/admin/gruppi` | Elenco gruppi e membri | Tutti (JWT) |
| POST | `/api/admin/gruppi` | Crea nuovo gruppo | Tutti (JWT) |

### Backup Database

| Metodo | Endpoint | Descrizione | Permessi |
|--------|----------|-------------|----------|
| GET | `/api/admin/backup/export` | Esporta database JSON | Tutti (JWT) |
| POST | `/api/admin/backup/import` | Importa database JSON | Admin solo |

### Statistiche

| Metodo | Endpoint | Descrizione | Permessi |
|--------|----------|-------------|----------|
| GET | `/api/admin/stats` | Statistiche database | Admin solo |

---

## 💻 Implementazione Frontend (JavaScript/React/Vue)

### 1. Login e Salvataggio Token

```javascript
// utils/auth.js
export async function login(username, password) {
    const response = await fetch('http://localhost:8000/api/auth/login', {
        method: 'POST',
        headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({username, password})
    });

    if (!response.ok) throw new Error('Login fallito');

    const data = await response.json();

    // Salva access_token in localStorage (o sessionStorage per sessioni brevi)
    localStorage.setItem('access_token', data.access_token);
    
    // Salva refresh_token in httpOnly cookie (più sicuro)
    // Oppure in localStorage se necessario
    localStorage.setItem('refresh_token', data.refresh_token);

    return data.user;
}

export async function logout() {
    const accessToken = localStorage.getItem('access_token');
    
    await fetch('http://localhost:8000/api/auth/logout', {
        method: 'POST',
        headers: {'Authorization': `Bearer ${accessToken}`}
    });

    // Cancella token
    localStorage.removeItem('access_token');
    localStorage.removeItem('refresh_token');
}
```

### 2. Richieste Protette con JWT

```javascript
// utils/api.js
export async function fetchWithAuth(endpoint, options = {}) {
    const accessToken = localStorage.getItem('access_token');
    
    if (!accessToken) {
        throw new Error('Nessun token JWT trovato - Effettua login');
    }

    const defaultHeaders = {
        'Authorization': `Bearer ${accessToken}`,
        'Content-Type': 'application/json'
    };

    // Aggiungi headers personalizzati se presenti
    if (options.headers) {
        defaultHeaders = {...defaultHeaders, ...options.headers};
    }

    const response = await fetch(`http://localhost:8000${endpoint}`, {
        ...options,
        headers: defaultHeaders
    });

    // Gestione token scaduto
    if (response.status === 401) {
        return handleTokenExpired(endpoint);
    }

    return response.json();
}

async function handleTokenExpired(endpoint) {
    const refreshToken = localStorage.getItem('refresh_token');

    try {
        // Prova a refreshare il token
        const refreshResponse = await fetch('http://localhost:8000/api/auth/refresh', {
            method: 'POST',
            headers: {'Content-Type': 'application/json'},
            body: JSON.stringify({refresh_token: refreshToken})
        });

        if (refreshResponse.ok) {
            const data = await refreshResponse.json();

            // Aggiorna token
            localStorage.setItem('access_token', data.access_token);

            // Riprova la richiesta originale
            return fetchWithAuth(endpoint);
        } else {
            throw new Error('Sessione scaduta. Effettua login di nuovo.');
        }
    } catch (error) {
        console.error('Token refresh fallito:', error);
        localStorage.removeItem('access_token');
        localStorage.removeItem('refresh_token');
        
        // Reindirizza alla pagina di login
        window.location.href = '/login';
        
        throw error;
    }
}

// Esempio uso:
async function getAllUsers() {
    try {
        const users = await fetchWithAuth('/api/admin/utenti');
        console.log('Utenti:', users);
        return users;
    } catch (error) {
        console.error('Errore:', error);
        throw error;
    }
}
```

### 3. Componente React per Login Form

```jsx
// components/LoginForm.jsx
import React, { useState } from 'react';
import { login } from '../utils/auth';

function LoginForm() {
    const [username, setUsername] = useState('');
    const [password, setPassword] = useState('');
    const [error, setError] = useState('');
    const [loading, setLoading] = useState(false);

    const handleSubmit = async (e) => {
        e.preventDefault();
        setLoading(true);
        setError('');

        try {
            await login(username, password);
            
            // Login riuscito - reindirizza alla dashboard
            window.location.href = '/dashboard';
        } catch (err) {
            setError(err.message || 'Login fallito. Controlla le credenziali.');
        } finally {
            setLoading(false);
        }
    };

    return (
        <form onSubmit={handleSubmit}>
            <div>
                <label>Username</label>
                <input 
                    type="text" 
                    value={username}
                    onChange={(e) => setUsername(e.target.value)}
                    required
                />
            </div>
            
            <div>
                <label>Password</label>
                <input 
                    type="password" 
                    value={password}
                    onChange={(e) => setPassword(e.target.value)}
                    required
                />
            </div>

            {error && <p style={{color: 'red'}}>{error}</p>}

            <button type="submit" disabled={loading}>
                {loading ? 'Login in corso...' : 'Accedi'}
            </button>
        </form>
    );
}

export default LoginForm;
```

---

## 🔒 Best Practices di Sicurezza

### 1. Storage dei Token

**Consigliato:**
- **Access Token**: `localStorage` (per semplicità) o `sessionStorage` (per sessioni brevi)
- **Refresh Token**: `httpOnly Cookie` (più sicuro, non accessibile via JavaScript)

**Da Evitare:**
- ❌ Non memorizzare token in URL params
- ❌ Non usare `document.cookie` per refresh_token (accessibile via XSS)

### 2. Gestione Sessioni

```javascript
// Esempio: Check session al caricamento pagina
window.addEventListener('load', async () => {
    const accessToken = localStorage.getItem('access_token');
    
    if (!accessToken || !isValidToken(accessToken)) {
        // Token scaduto o non valido - reindirizza a login
        window.location.href = '/login';
        return;
    }

    // Sessione valida - continua navigazione
});

function isValidToken(token) {
    try {
        const payload = jwtDecode(token);  // Usa library JWT
        const currentTime = Math.floor(Date.now() / 1000);
        
        return payload.exp > currentTime;
    } catch (error) {
        return false;
    }
}
```

### 3. Rate Limiting (Protezione Brute Force)

L'applicazione include già un sistema di rate limiting per il login:

```python
# app/security.py - Limite tentativi
class LimiteTentativi:
    def __init__(self):
        self.max_attempts = 5
        self.lockout_duration = 300  # 5 minuti
    
    async def check(self, ip_address):
        # Implementazione rate limiting
        pass
```

### 4. Password Policy

Requisiti password (implementati in `security.py`):

- ✅ Minimo **10 caratteri**
- ✅ Almeno una **lettera maiuscola**
- ✅ Almeno una **lettera minuscola**
- ✅ Almeno un **numero**
- ❌ Non può essere troppo semplice (lista password comuni)

---

## 🧪 Testing JWT Authentication

### Script di Test Completo

Esegui lo script di esempio per testare l'intero flusso:

```bash
cd riepiloghi_web
python examples/jwt_test_example.py
```

Questo script testerà:
1. ✅ Registrazione utente
2. ✅ Login e ottenimento token
3. ✅ Accesso endpoint admin protetti
4. ✅ Refresh token (quando necessario)
5. ✅ Logout

### Test Manuali con curl

**Login:**
```bash
curl -X POST http://localhost:8000/api/auth/login \
  -H "Content-Type: application/json" \
  -d '{"username":"admin","password":"Admin123!@#"}'
```

**Endpoint Protetto (con token):**
```bash
TOKEN="eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9..."
curl http://localhost:8000/api/admin/utenti \
  -H "Authorization: Bearer $TOKEN"
```

---

## 📊 Monitoraggio e Logging

### Log Eventi di Autenticazione

L'applicazione traccia automaticamente:
- ✅ Login riusciti/falliti
- ✅ Token refresh
- ✅ Logout
- ❌ Tentativi falliti (con rate limiting)

Per abilitare logging dettagliato, modifica `app/main.py`:

```python
# Aggiungi middleware di logging
@app.middleware("http")
async def log_requests(request: Request, call_next):
    response = await call_next(request)
    
    if request.url.path.startswith("/api/admin"):
        print(f"[{datetime.now()}] {request.method} {request.url.path}")
    
    return response
```

---

## 🚨 Troubleshooting

### Problema: Token non valido (401 Unauthorized)

**Cause:** Token scaduto o invalido

**Soluzione:**
```javascript
// Refresh token automaticamente
const refreshToken = localStorage.getItem('refresh_token');
await fetch('/api/auth/refresh', {
    method: 'POST',
    body: JSON.stringify({refresh_token: refreshToken})
});
```

### Problema: SECRET_KEY non impostata

**Errore:** `ImportError: Installare python-jose-cryptography`

**Soluzione:**
```bash
# Genera SECRET_KEY
python generate_secret_key.py

# Copia il valore in .env
SECRET_KEY=il_valore_generato
```

### Problema: python-jose non installato

**Errore:** Modulo JWT non trovato

**Soluzione:**
```bash
pip install python-jose[cryptography]
```

---

## 📚 Risorse Aggiuntive

- [JWT.io - Introduction to JSON Web Tokens](https://jwt.io/introduction)
- [FastAPI Security Documentation](https://fastapi.tiangolo.com/tutorial/security/)
- [OWASP Authentication Cheat Sheet](https://cheatsheetseries.owasp.org/cheatsheets/Authentication_Cheat_Sheet.html)

---

## 🔄 Roadmap Futura

- [ ] Implementazione token revocation (blacklist)
- [ ] Supporto OAuth2/OpenID Connect
- [ ] Multi-factor authentication (MFA)
- [ ] Session management avanzato con Redis
- [ ] Audit log completo per tutte le operazioni admin

---

**Ultimo aggiornamento:** 7 Dicembre 2026  
**Versione:** JWT Authentication v1.0
