# Integração: como um app usa o mini-ID

Um app passa a usar o mini-ID em três passos: entra na lista de apps, recebe um Client ID e confere os tokens que chegam. Quem pode o quê dentro do app é regra do próprio app.

## 1. Pôr o app na lista

Acrescente o app em `ops/deploy/config/oauth-clients.json`:

```json
{
  "client_name": "Nome que aparece na tela de consentimento",
  "redirect_uris": ["https://app.exemplo.com/oauth/callback"],
  "audience": "https://app.exemplo.com"
}
```

| Campo | Regra |
|---|---|
| `client_name` | Único. Aparece para a pessoa na tela de consentimento |
| `redirect_uris` | Só `https://`. Para um conector MCP no Claude: `https://claude.ai/api/mcp/auth_callback` |
| `audience` | O endereço do app. Os tokens dele saem com `aud` igual a este valor. Para um MCP, o endereço do `/mcp` |

Faça merge na `main`. O deploy roda sozinho (`backend`), cria o cliente e mostra o **Client ID** no resumo da execução (Actions → Deploy). Ver [DEPLOY.md](DEPLOY.md).

O arquivo é a única fonte: um app que sai da lista é apagado do Supabase no próximo deploy, e os tokens e consentimentos dele deixam de valer.

## 2. Configurar o app

| Configuração | Valor |
|---|---|
| Emissor (`iss`) | `https://yhxvckavuwghgzbqrcxm.supabase.co/auth/v1` |
| Descoberta OIDC | `https://yhxvckavuwghgzbqrcxm.supabase.co/auth/v1/.well-known/openid-configuration` |
| Autorização | `https://yhxvckavuwghgzbqrcxm.supabase.co/auth/v1/oauth/authorize` |
| Token | `https://yhxvckavuwghgzbqrcxm.supabase.co/auth/v1/oauth/token` |
| Chaves públicas (JWKS) | `https://yhxvckavuwghgzbqrcxm.supabase.co/auth/v1/.well-known/jwks.json` |
| Client ID | O do resumo do deploy |
| Tipo de cliente | Público, código de autorização com PKCE, sem segredo |
| Escopos | `openid email profile offline_access` |

Um servidor MCP publica em `/.well-known/oauth-protected-resource` o próprio endereço (`resource`) e o emissor acima (`authorization_servers`), e responde `401` com `WWW-Authenticate: Bearer resource_metadata="…"` quando falta o token.

## 3. Conferir cada token

O app aceita um token só se todas as condições abaixo valem:

| Claim | Condição |
|---|---|
| assinatura | Confere com as chaves do JWKS (hoje ES256). Sem chamar o Supabase |
| `iss` | Igual ao emissor |
| `aud` | Igual à `audience` do app |
| `client_id` | Igual ao Client ID do app |
| `exp` | No futuro |
| `role` | `authenticated` |
| `is_anonymous` | Não é `true` |

A pessoa é o `sub` (UUID). E-mail e nome vêm em `email` e `user_metadata`.

## Exemplo: Powerhouse Lab

O Lab segue exatamente isto. No `wrangler.jsonc` do repositório `powerhouse-lab`:

| Variável | Valor |
|---|---|
| `AUTH_ISSUER` | O emissor acima |
| `AUTH_AUDIENCE` | `https://lab.danpowerhouse.com/mcp` |
| `AUTH_CLIENT_ID` | O Client ID de "Powerhouse Lab · Claude" |

A conferência fica em `src/mcp.ts` (`authenticate`). As permissões ficam na tabela `operators` do Lab.

## Tirar um app

1. Apague a entrada em `ops/deploy/config/oauth-clients.json` e faça merge.
2. O deploy apaga o cliente e a audiência dele. Todos os tokens do app deixam de ser renovados.

## Convidar a partir de outro serviço

Um serviço da lista (hoje só o Powerhouse Lab) pode pedir convites sem passar pelo `/admin`.

```
POST https://id.danpowerhouse.com/api/invite
Authorization: Bearer <token do serviço>
Content-Type: application/json

{ "email": "pessoa@exemplo.pt", "invited_by": "<UUID no mini-ID de quem pediu>" }
```

| Resposta | Quando |
|---|---|
| `201 { user_id, email, status: "invited" }` | Convite enviado. `user_id` é o UUID da nova conta |
| `409 { error: "ALREADY_EXISTS", user_id }` | O e-mail já tem conta |
| `400 { error: "INVALID_EMAIL" }` | E-mail inválido |
| `401 { error: "UNAUTHORIZED" }` | Token ausente ou errado |
| `503 { error: "INVITES_DISABLED" }` | Worker sem `SUPABASE_SECRET_KEY` |

A conta guarda em `app_metadata.invitation` por qual serviço e por quem foi convidada. Serviços e segredos: `SERVICES` em `apps/identity/lib/service-invite.mjs`. O token do Lab é o segredo `LAB_INVITE_TOKEN`, igual nos Workers `mini-identity` e `powerhouse-lab`.
