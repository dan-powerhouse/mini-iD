# mini-ID — identidade guarda-chuva

**Endereço:** https://id.danpowerhouse.com · **Emissor:** Supabase Auth (`yhxvckavuwghgzbqrcxm`) · **Tela:** Worker `mini-identity`

O mini-ID responde duas perguntas: **quem é você** e **por qual app você entrou**. Não tem tenant, workspace nem permissão de app. Cada app decide se tem tenant e o que cada pessoa pode fazer nele.

## Modelo

| Conceito | Onde vive | Observação |
|---|---|---|
| **Pessoa (usuário)** | `auth.users` | UUID estável = "seu mini-ID". É o id que os apps usam para reconhecer a pessoa. |
| **App** | cliente OAuth (`auth.oauth_clients`) | O mini-ID conhece os apps só por aqui: nome, endereço de retorno e audiência. |
| **Audiência por app** | `private.oauth_client_audience` | Tokens do app saem com `aud` = endereço dele. Sem linha aqui, vale o comportamento antigo (registry). |
| **Consentimento** | `auth.oauth_consents` | A pessoa autoriza cada app; revoga em *Connected apps*. |
| **Admin do mini-ID** | `app_metadata.mini_id_admin = true` no usuário | Vale só para o mini-ID (página `/admin`, só leitura). Não dá poder em nenhum app. |

## Telas

`/login` · `/signup` · `/recover` · `/passkey/setup` · `/oauth/consent` · `/account` (UUID, passkeys, apps, sair em todos os dispositivos) · `/account/connected-apps` · `/admin` · `/sign-out`.

## Como um app novo passa a usar o mini-ID

1. **Uma entrada em `ops/deploy/config/oauth-clients.json`:** nome (aparece na tela de consentimento), endereço de retorno (Claude: `https://claude.ai/api/mcp/auth_callback`) e `audience` (o endereço do app, ex.: `https://app.exemplo.com/mcp`).
2. **Push e Actions → Deploy → Run workflow → `auth`.** O deploy cria o cliente público, grava a audiência em `private.oauth_client_audience` e mostra o *client id* no resumo da execução.
3. **No app:** aceitar só tokens com `iss` = `https://yhxvckavuwghgzbqrcxm.supabase.co/auth/v1`, `aud` = o endereço dele e `client_id` = o dele, conferidos pelas chaves públicas (`/auth/v1/.well-known/jwks.json`). A pessoa é o `sub` (UUID). Quem pode o quê é tabela do próprio app.

O mini-ID não avisa os apps sobre cadastros: cada app conhece a pessoa quando ela entra nele (e autoriza).

## Admin

```sql
-- dar / tirar a marca de admin do mini-ID
update auth.users set raw_app_meta_data = raw_app_meta_data || '{"mini_id_admin": true}'  where id = '<uuid>';
update auth.users set raw_app_meta_data = raw_app_meta_data - 'mini_id_admin'            where id = '<uuid>';
```
A página `/admin` usa `public.identity_admin_overview()`, que confere a marca no banco a cada chamada e recusa tokens de apps.

## Configuração do Supabase Auth (painel)

- **Site URL:** `https://id.danpowerhouse.com` · **Redirect URLs:** `https://id.danpowerhouse.com/auth/callback`
- **OAuth Server:** ligado, caminho de autorização `/oauth/consent`, registro dinâmico desligado.
- **Passkeys:** RP ID `id.danpowerhouse.com`, origem `https://id.danpowerhouse.com`, nome `mini-ID`. Passkeys ficam presas ao RP ID: trocar o domínio exige recriá-las.
- **Hook de token:** `private.mcp_access_token_hook` (audiência por app, depois o caminho do registry).
- **E-mail:** Cloudflare Email Sending por SMTP (`smtp.mx.cloudflare.net:465`, usuário `api_token`), remetente `mini-ID <no-reply@danpowerhouse.com>`. A senha é o segredo do GitHub `CLOUDFLARE_API_TOKEN` (só *Email Sending: Edit*). No plano gratuito do Workers só chegam e-mails a destinos verificados na conta Cloudflare; para qualquer pessoa, Workers Paid.
- **Tudo isso é código:** `Actions → Deploy → Run workflow → auth` aplica hook, URLs, OAuth, passkeys, SMTP e clientes OAuth com a audiência (`ops/deploy/deploy.sh auth`).
- **Recebimento:** Email Routing em `danpowerhouse.com` encaminha `contato@`, `dan@`, `security@`, `privacidade@`, `postmaster@` e `abuse@` para o iCloud; `no-reply@` não recebe.

## Legado

As migrações do mini-registry (workspace, grants, processos) continuam no histórico porque estão aplicadas no banco; estão **congeladas**. O hook antigo virou `private.registry_access_token_hook` e só vale para clientes sem audiência própria.
