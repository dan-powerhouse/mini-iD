# Desenvolvimento

## Estrutura

```
apps/identity/            telas (Next.js 15, OpenNext para Cloudflare Workers)
  app/                    rotas (login, recover, auth/confirm, oauth/consent, account, admin…)
  components/, lib/       componentes e lógica de autenticação
  tests/                  testes (node --test)
  .env.production         configuração pública do build de produção
  wrangler.jsonc          Worker mini-identity
supabase/
  config.toml             Supabase Auth (valores locais; produção vem do deploy)
  migrations/             migrações do banco
  migration-manifest.json hash de cada migração
ops/
  deploy/                 deploy do lado Supabase (deploy.sh e scripts Python)
  deploy/config/          production.env e oauth-clients.json
  ci/                     conferência das migrações
  tests/                  testes dos scripts (unittest) e do banco (SQL)
.github/workflows/        CI, Deploy e verificação de segredos
```

## Telas localmente

Node.js 22:

```sh
cd apps/identity
npm ci
cp .env.example .env.local     # deixe em branco para ver só a interface
npm run dev                    # http://localhost:3000
```

Para login de verdade, preencha `.env.local` com a URL e a chave publicável de um projeto Supabase. Passkeys só funcionam no domínio configurado como RP ID.

## Testes

Os mesmos que o CI roda em todo push e pull request:

| O quê | Comando |
|---|---|
| Telas | `cd apps/identity && npm test && npm run typecheck && npm run build` |
| Scripts de deploy | `python3 -m unittest discover -s ops/tests -t . -p 'test_*.py'` |
| Migrações | `python3 ops/ci/check-migration-history.py` |
| Banco | `psql -v ON_ERROR_STOP=1 -f ops/tests/database/auth_stub.sql -f supabase/migrations/<arquivo>.sql -f ops/tests/database/mini_id_test.sql` num PostgreSQL vazio |
| Shell | `shellcheck -x ops/deploy/*.sh ops/deploy/lib/*.sh` |

## Regras

- **Migração:** uma mudança no banco é um arquivo novo em `supabase/migrations/` (`AAAAMMDDHHMMSS_nome.sql`). Uma migração já aplicada nunca é editada. Depois de criar o arquivo, acrescente-o em `supabase/migration-manifest.json` (versão, nome e sha256 do arquivo) e cubra o comportamento em `ops/tests/database/mini_id_test.sql`.
- **Objetos do mini-ID** ficam no schema `private`. Só a visão do admin fica em `public`, porque as telas a chamam pela API.
- **Funções `security definer`** sempre com `set search_path = ''` e `revoke` explícito de `public`, `anon`, `authenticated` e `service_role`.
- **Segredos** nunca no repositório. A chave publicável do Supabase é pública por natureza e pode aparecer.
- **Apps OAuth** só mudam por `ops/deploy/config/oauth-clients.json` ([INTEGRACAO.md](INTEGRACAO.md)).
- **Edge Functions e Storage** não são usados. Se um dia forem, são declarados em `supabase/config.toml`; o deploy apaga o que não estiver declarado.
