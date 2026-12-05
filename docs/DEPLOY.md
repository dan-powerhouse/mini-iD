# Deploy

Tudo vai para o ar a partir da `main`. As telas são publicadas pela Cloudflare; o lado Supabase, pelo GitHub Actions.

## O que publica o quê

| Mudança na `main` | Quem publica | O quê |
|---|---|---|
| `apps/identity/**` (e qualquer outro push) | Cloudflare Workers Builds | Worker `mini-identity` em `id.danpowerhouse.com` |
| `supabase/**`, `ops/deploy/**`, `.github/workflows/deploy.yml` | GitHub Actions → Deploy (`backend`) | Migrações, hook de token, configuração do Auth, apps OAuth, limpeza de funções e buckets |
| Manual: Actions → Deploy → Run workflow | GitHub Actions → Deploy | `verify`, `auth` ou `backend` |

Toda execução do Deploy termina com `verify`.

## Alvos do deploy

`bash ops/deploy/deploy.sh <alvo>` (o workflow roda o mesmo script):

| Alvo | Faz | Precisa |
|---|---|---|
| `verify` | Só lê: hook, servidor OAuth, OIDC, JWKS, configuração do Auth, página de login no ar, nenhuma função ou bucket extra | `SUPABASE_ACCESS_TOKEN` |
| `auth` | 1. Hook de token. 2. URLs, servidor OAuth, passkeys e e-mail do Auth. 3. Apps OAuth iguais a `oauth-clients.json`. 4. Funções e buckets iguais a `supabase/config.toml` | `SUPABASE_ACCESS_TOKEN` (e `SMTP_PASSWORD` se o e-mail mudar) |
| `backend` | `supabase db push` das migrações e depois tudo do `auth` | `SUPABASE_ACCESS_TOKEN` |

O script nunca reseta nem popula o banco e nunca roda `supabase config push`.

## Configuração

Valores públicos em `ops/deploy/config/production.env` (lidos como dados, nunca executados):

| Chave | Valor |
|---|---|
| `SUPABASE_PROJECT_REF` | `yhxvckavuwghgzbqrcxm` |
| `IDENTITY_ORIGIN` | `https://id.danpowerhouse.com` |
| `IDENTITY_PASSKEYS` | `on` |
| `SMTP_SENDER` | `no-reply@danpowerhouse.com` |

As telas leem `apps/identity/.env.production` (URL do Supabase, chave publicável e endereço do Identity). Nada ali é segredo.

## Segredos

No ambiente `production` do GitHub (Settings → Environments → production):

| Segredo | Para quê |
|---|---|
| `SUPABASE_ACCESS_TOKEN` | Management API do Supabase |
| `SUPABASE_DB_PASSWORD` | Opcional. Sem ele, o Supabase CLI entra no banco com um acesso temporário criado pelo token |
| `CLOUDFLARE_API_TOKEN` | Senha do SMTP (Cloudflare Email Sending), se não houver `CLOUDFLARE_SMTP_TOKEN` |
| `CLOUDFLARE_SMTP_TOKEN` | Opcional: token só com *Email Sending: Edit* |

Os segredos nunca vão para o repositório, para a saída do script ou para a linha de comando.

### Segredo do Worker

O Worker `mini-identity` tem um segredo próprio, usado só em `/admin` (convidar, bloquear, apagar):

| Segredo | Onde criar | Onde guardar |
|---|---|---|
| `SUPABASE_SECRET_KEY` | Supabase → projeto → Project Settings → API Keys → *Secret keys* → criar uma chave com o nome `mini-identity` (começa com `sb_secret_`) | Cloudflare → Workers & Pages → `mini-identity` → Settings → Variables and Secrets → Add → tipo *Secret* |

Para trocar: crie uma chave nova, substitua o segredo no Worker e apague a antiga no Supabase.

## Workers Builds (telas)

No painel da Cloudflare, Worker `mini-identity` → Settings → Build:

| Campo | Valor |
|---|---|
| Repositório | `dan-powerhouse/mini-iD`, branch `main` |
| Pasta raiz | `apps/identity` |
| Build | `npm ci && npm run cf:build` |
| Deploy | `npx wrangler deploy` |

## Conferir

- **Lado Supabase:** Actions → Deploy → Run workflow → `verify`.
- **Telas:** Workers & Pages → `mini-identity` → Deployments.
- **Login:** abrir https://id.danpowerhouse.com/login.

## Rodar localmente

Com Git, Python 3.11+ e Node.js 22 (o script oferece instalar o que faltar), a partir de uma `main` limpa:

```sh
bash ops/deploy/deploy.sh verify --dry-run   # mostra os passos
bash ops/deploy/deploy.sh verify             # pede o token escondido
```

Para `auth` e `backend`, o script pede para digitar o project ref antes de mudar algo.
