# dinheiro

## API local

```bash
python3 -m venv venv && source venv/bin/activate
pip install -r requirements.txt
uvicorn api.main:app --reload --port 8000
```

Configure as variáveis do Firebase e, para habilitar a análise com Gemini,
defina `GEMINI_API_KEY` no ambiente local. Sem essa chave, a rota de IA usa um
fallback local baseado em palavras-chave para manter o desenvolvimento possível.

Endpoint de interpretação:

```bash
curl -X POST http://localhost:8000/api/ai/parse-request \
  -H 'Content-Type: application/json' \
  -d '{"mensagem":"Meu PC está esquentando, travando e quero colocar um SSD mais rápido"}'
```

## Frontend

```bash
npm install
npm run dev
```

O Vite encaminha `/api` para `http://127.0.0.1:8000` durante o desenvolvimento.
Mantenha a API e o Vite em execução em terminais separados. Para habilitar o
login com PIN, defina `APP_ACCESS_PIN` no arquivo `.env` na raiz do projeto
e reinicie a API. O backend valida o PIN e mantém a sessão em um cookie HttpOnly.
Em desenvolvimento local, sem PIN configurado, a aplicação abre diretamente.

## Git

```bash
git add .
git commit -m "feat: add client-side PDF export and PIN access guard"
git push origin main
```

Para usar o financeiro local sem credenciais Firebase, adicione
`FINANCE_LOCAL_STORAGE=1` ao `.env` e reinicie a API. Os registros ficam em
`.local/finance.sqlite3`. Ao configurar o Firestore, os dados do SQLite
continuam no computador e a aplicação passa a consultar o Firestore.
