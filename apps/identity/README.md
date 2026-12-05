# Identity (apps/identity)

Telas do mini-ID: login, cadastro, recuperação, consentimento de apps, conta e admin. Next.js 15 publicado no Cloudflare Workers (OpenNext) como Worker `mini-identity`.

- Rotas e fluxos: [docs/ARQUITETURA.md](../../docs/ARQUITETURA.md)
- Rodar e testar: [docs/DESENVOLVIMENTO.md](../../docs/DESENVOLVIMENTO.md)
- Publicação: [docs/DEPLOY.md](../../docs/DEPLOY.md)

```sh
npm ci
cp .env.example .env.local
npm run dev        # http://localhost:3000
npm test && npm run typecheck && npm run build
```

Nunca ponha credenciais de servidor neste pacote: o navegador recebe só a URL do Supabase e a chave publicável.
