# Arquitetura

O mini-ID é feito de duas peças: as telas (Worker `mini-identity`) e o Supabase Auth. O banco do Supabase só guarda o que o Auth precisa e quatro objetos próprios do mini-ID.

## Peças

| Peça | Onde roda | Pasta | Faz |
|---|---|---|---|
| Identity | Worker `mini-identity` em `id.danpowerhouse.com` | `apps/identity/` | Telas de login, aceite de convite, recuperação, consentimento de apps, conta e admin (convites e bloqueio) |
| Supabase Auth | Projeto `yhxvckavuwghgzbqrcxm` | `supabase/config.toml` | Usuários, passkeys, links por e-mail, servidor OAuth 2.1, chaves de assinatura |
| Banco | Mesmo projeto | `supabase/migrations/` | Audiência por app, hook de token, visão do admin |
| Deploy | GitHub Actions e Cloudflare Workers Builds | `ops/deploy/`, `.github/workflows/` | Publica e confere tudo ([DEPLOY.md](DEPLOY.md)) |

## Dados

| Dado | Onde | Observação |
|---|---|---|
| Pessoa | `auth.users` | O `id` (UUID) é o "mini-ID" da pessoa. É o `sub` dos tokens |
| Passkey | `auth.webauthn_credentials` | Presa ao domínio `id.danpowerhouse.com` |
| App | `auth.oauth_clients` | Cliente público (PKCE, sem segredo). A lista oficial é `ops/deploy/config/oauth-clients.json` |
| Audiência do app | `private.oauth_client_audience` | O `aud` que os tokens daquele app recebem |
| Consentimento | `auth.oauth_consents` | A pessoa autoriza cada app e pode revogar em `/account/connected-apps` |
| Admin do mini-ID | `app_metadata.mini_id_admin = true` no usuário | Vale só para a página `/admin`, que é só leitura. Não dá poder em nenhum app |

Objetos do mini-ID no banco (uma migração só, `supabase/migrations/20261205180000_mini_id.sql`):

| Objeto | Para quê |
|---|---|
| `private.oauth_client_audience` | Endereço (audiência) de cada app |
| `private.access_token_hook(jsonb)` | Hook do Supabase Auth: põe a audiência do app no `aud` do token |
| `private.is_identity_admin()` | Confere a marca de admin numa sessão direta |
| `public.identity_admin_overview()` | Lista usuários e apps para a página `/admin` |

O mini-ID não usa Edge Functions nem Storage. O deploy apaga qualquer função ou bucket que apareça no projeto.

## Fluxos

**Login direto** (a pessoa entra no próprio mini-ID):

1. `/login` com passkey, ou link por e-mail em `/login` ou `/recover`.
2. Primeira vez: convite de um admin em `/admin` → link do e-mail → `/auth/confirm` (botão Aceitar) → `/passkey/setup`. Não há cadastro aberto: o Auth está com `disable_signup` e o link por e-mail nunca cria conta.
3. A sessão fica no domínio do mini-ID. O token tem `aud = authenticated` e não tem `client_id`.

**Login de um app** (OAuth 2.1, código de autorização com PKCE):

1. O app manda a pessoa para `/auth/v1/oauth/authorize` do Supabase.
2. O Supabase leva a pessoa a `/oauth/consent` no mini-ID. Ela entra (se ainda não estiver) e autoriza o app.
3. O app troca o código por tokens em `/auth/v1/oauth/token`.
4. O hook põe `aud` = endereço do app. O token tem `client_id` do app e `sub` = UUID da pessoa.

## Telas

| Rota | Faz |
|---|---|
| `/login` | Passkey ou link por e-mail |
| `/signup` | Leva ao login com o aviso "só por convite" |
| `/recover` | Link por e-mail quando a passkey não está disponível |
| `/auth/check-email`, `/auth/callback`, `/auth/error` | Etapas do link por e-mail |
| `/auth/confirm` | Aceitar um convite (o convite só é usado ao apertar o botão) |
| `POST /api/invite` | Convite pedido por outro serviço (hoje o Lab), com token próprio |
| `/passkey/setup` | Criar passkey depois de confirmar o e-mail |
| `/oauth/consent` | Autorizar ou negar um app |
| `/account` | UUID, passkeys, apps conectados, sair em todos os dispositivos |
| `/account/connected-apps` | Ver e revogar apps |
| `/admin` | Convidar, bloquear e apagar contas; ver apps (só para admins do mini-ID) |
| `/sign-out`, `/auth/signed-out` | Sair |

## Fronteiras

- O mini-ID não tem tenant, workspace nem permissão de app.
- O mini-ID conhece um app só como cliente OAuth: nome, endereço de retorno e audiência.
- Contas só por convite. A chave secreta do Supabase (`SUPABASE_SECRET_KEY`) fica só no Worker `mini-identity` e só é usada depois de confirmar que quem pede é admin.
- O mini-ID avisa um app só: o Powerhouse Lab. Gatilhos no banco (migração `lab_eventos`, com `pg_net`) mandam para `https://lab.danpowerhouse.com/hooks/mini-id` quando uma conta é criada, muda ou é apagada (`identity.*`) e quando uma sessão começa, troca de token ou termina (`session.*`). O aviso leva só ids e o tipo, nunca e-mail, e sai assíncrono, sem atrasar o login. Sem o secret `lab_hook_secret` no Vault, nada é enviado. Os outros apps conhecem a pessoa quando ela entra neles.
