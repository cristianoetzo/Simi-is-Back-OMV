# 🚀 Quick Start Guide - Riepiloghi Web

## Avvio Rapido in 5 Minuti

### Prerequisiti
- ✅ Python 3.10+ 
- ✅ pip (Python package manager)
- ✅ Git (opzionale, per clonare il repository)
- ✅ Docker & Docker Compose (opzionale)

---

## 📦 **Opzione 1: Avvio Locale**

### 1️⃣ Installa Dipendenze
```bash
# Crea un ambiente virtuale (consigliato)
python -m venv venv
source venv/bin/activate  # Windows: venv\Scripts\activate

# Installa le dipendenze
pip install -r requirements.txt
```

### 2️⃣ Configura Ambiente
```bash
# Crea file .env (copia da esempio)
cp .env.example .env

# Modifica le variabili d'ambiente se necessario
# Minimo: secret_key deve essere presente
```

### 3️⃣ Genera Secret Key (se non esiste)
```bash
python -c "from secrets import token_urlsafe; print(token_urlsafe(32))" > .key
```

### 4️⃣ Avvia l'Applicazione
```bash
# Windows
uvicorn app.main:create_app --reload --host 0.0.0.0 --port 8000

# Linux/Mac
uvicorn app.main:create_app --reload --host 0.0.0.0 --port 8000
```

### 5️⃣ Accedi all'API
```bash
# Documentazione API (Swagger UI)
http://localhost:8000/api/docs

# Test login
curl -X POST http://localhost:8000/api/auth/login \
  -d "username=admin" \
  -d "password=password123"
```

---

## 🐳 **Opzione 2: Docker**

### 1️⃣ Build e Avvio
```bash
# Avvia tutti i servizi (web + redis)
docker-compose up -d

# Verifica che siano in esecuzione
docker-compose ps
```

### 2️⃣ Accedi all'API
```bash
# Documentazione API
http://localhost:8000/api/docs

# Test login
curl -X POST http://localhost:8000/api/auth/login \
  -d "username=admin" \
  -d "password=password123"
```

### 3️⃣ Stop i Servizi
```bash
docker-compose down
```

---

## 🧪 **Test Rapido**

### Test Login API
```bash
curl -X POST http://localhost:8000/api/auth/login \
  -d "username=admin" \
  -d "password=password123" | jq .
```

### Verifica Token
```bash
# Sostituisci TOKEN con il token ottenuto dal login
TOKEN="eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9..."

curl http://localhost:8000/api/auth/verify \
  -H "Authorization: Bearer $TOKEN" | jq .
```

---

## 📝 **Configurazione Essenziale**

### Variabili d'Ambiente Minime (`.env`)
```bash
# Database
DB_URL=sqlite:///data/riepiloghi.db

# Sicurezza
SECRET_KEY=your-secret-key-here-minimo-32-caratteri
JWT_ACCESS_TOKEN_EXPIRE_SECONDS=86400  # 24 ore
JWT_REFRESH_TOKEN_EXPIRE_SECONDS=604800 # 7 giorni

# CORS (opzionale, lascia vuoto per disabilitare)
CORS_ORIGINS=http://localhost:3000

# Redis (opzionale, lascia vuoto per in-memory fallback)
REDIS_URL=redis://localhost:6379/0
```

---

## 🔧 **Comandi Utili**

### Sviluppo
```bash
# Avvia con hot-reload
uvicorn app.main:create_app --reload --host 0.0.0.0 --port 8000

# Esegui solo i test JWT
pytest tests/test_jwt_integration.py -v

# Genera report di coverage
pytest --cov=app --cov-report=html
```

### Docker Development
```bash
# Avvia container di sviluppo con hot-reload
docker-compose -f docker-compose.dev.yml up app

# Accedi al container shell
docker-compose exec app bash
```

---

## 📚 **Documentazione Completa**

| Documento | Contenuto |
|-----------|-----------|
| `README.md` | Guide complete e avvio rapido |
| `.env.example` | Tutte le variabili d'ambiente |
| `QUICK_START.md` | Questa guida |
| `IMPLEMENTATION_SUMMARY.md` | Dettagli implementazione |
| `CHANGELOG.md` | Storia delle versioni |

---

## 🎯 **Prossimi Passi**

### 1. Esplora l'API
```bash
# Apri la documentazione interattiva
http://localhost:8000/api/docs
```

### 2. Esegui i Test
```bash
# Installa dipendenze di sviluppo
pip install -r requirements-dev.txt

# Esegui tutti i test
pytest tests/ -v --cov=app
```

### 3. Configura Database
```bash
# Per SQLite (default)
# Niente da fare, usa data/riepiloghi.db

# Per PostgreSQL
DB_URL=postgresql://user:password@localhost/dbname

# Avvia migrations
alembic upgrade head
```

---

## 🆘 **Troubleshooting**

### Problema: `ModuleNotFoundError`
```bash
# Soluzione: Attiva ambiente virtuale
source venv/bin/activate  # Linux/Mac
venv\Scripts\activate     # Windows
```

### Problema: `Port 8000 already in use`
```bash
# Cambia porta
uvicorn app.main:create_app --reload --port 8001
```

### Problema: Redis non disponibile
```bash
# Il sistema usa fallback in-memory automaticamente
# Niente da fare, funziona comunque!
```

### Problema: Database SQLite bloccato (Windows)
```bash
# Chiudi altri processi che usano il database
taskkill /F /IM python.exe
```

---

## 📞 **Supporto**

Per problemi o domande:
- 🔍 Apri un issue su GitHub
- 💬 Partecipa alle discussioni nella community
- 📧 Contatta lo sviluppatore

---

## ✅ **Checklist Avvio**

- [ ] Python 3.10+ installato
- [ ] Dipendenze installate (`pip install -r requirements.txt`)
- [ ] File `.env` configurato
- [ ] Secret key generata (se necessario)
- [ ] Applicazione avviata con successo
- [ ] API docs accessibile (`http://localhost:8000/api/docs`)

---

**Buon divertimento con Riepiloghi Web!** 🎉

*Versione 2.0.0 - Production Ready*
