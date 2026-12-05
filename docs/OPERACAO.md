# Operação

## Conferir se está tudo bem

Actions → Deploy → Run workflow → `verify`. Confere hook, servidor OAuth, OIDC, JWKS, configuração do Auth, a página de login no ar e que não há função ou bucket sobrando.

## Logs

| O quê | Onde |
|---|---|
| Logins, tokens, erros do Auth | Supabase → projeto `yhxvckavuwghgzbqrcxm` → Logs → Auth |
| Telas | Cloudflare → Workers & Pages → `mini-identity` → Observability |
| Deploys | GitHub → Actions → Deploy |

## Convidar, bloquear e apagar contas

Não existe cadastro aberto. Em https://id.danpowerhouse.com/admin (só admins):

| Ação | Efeito |
|---|---|
| **Send invitation** | A pessoa recebe um e-mail com um link de uso único. Ela abre, aperta *Accept invitation* e cria a passkey |
| **Block** | Não entra mais nem renova tokens. Tokens já emitidos expiram em até uma hora |
| **Unblock** | Volta a entrar |
| **Delete account** | Apaga a conta, as passkeys e as autorizações de apps. Para voltar, novo convite |

Um admin não bloqueia nem apaga a própria conta pela página.

Essas ações usam o segredo `SUPABASE_SECRET_KEY` do Worker `mini-identity`. Sem ele, a página avisa e só mostra a lista. Ver [DEPLOY.md](DEPLOY.md#segredo-do-worker).

O acesso a cada app continua sendo regra do app: no Lab, a pessoa ainda precisa de uma linha em `operators`.

## Admin do mini-ID

A marca de admin abre a página `/admin`. No SQL Editor do Supabase:

```sql
-- dar
update auth.users set raw_app_meta_data = raw_app_meta_data || '{"mini_id_admin": true}' where id = '<uuid>';
-- tirar
update auth.users set raw_app_meta_data = raw_app_meta_data - 'mini_id_admin' where id = '<uuid>';
```

O UUID da pessoa aparece em https://id.danpowerhouse.com/account.

## Pessoa sem passkey

1. A pessoa abre `/recover` e pede o link por e-mail.
2. Entra pelo link e cria uma passkey nova em `/account`.

Passkeys ficam presas a `id.danpowerhouse.com`. Uma troca de domínio exige recriar todas.

## E-mail não chega

O e-mail sai pela Cloudflare Email Sending (SMTP `smtp.mx.cloudflare.net:465`, remetente `no-reply@danpowerhouse.com`).

- No plano gratuito do Workers, só chega a destinos verificados na conta Cloudflare. Para convidar qualquer pessoa, é preciso o Workers Paid.
- A senha do SMTP é o segredo `CLOUDFLARE_SMTP_TOKEN` (ou `CLOUDFLARE_API_TOKEN`) com *Email Sending: Edit*. Depois de trocar o segredo, rode o Deploy `auth`.
- Erros de envio aparecem nos logs do Auth.

## Revogar um app

- **Para uma pessoa:** ela revoga em `/account/connected-apps`.
- **Para todos:** tire o app de `ops/deploy/config/oauth-clients.json` e faça merge ([INTEGRACAO.md](INTEGRACAO.md)).
- **Sair de todos os dispositivos:** a pessoa usa a opção em `/account`.

## Login parou de emitir tokens

Se o hook de token falhar, o Auth não emite tokens. Para desligar o hook na hora, num computador com Python e o token do Supabase:

```sh
SUPABASE_ACCESS_TOKEN=... python3 ops/deploy/configure_auth_hook.py disable --project-ref yhxvckavuwghgzbqrcxm
```

Sem o hook, os tokens saem com `aud = authenticated` e os apps que conferem a própria audiência (como o Lab) recusam até o hook voltar. Para religar, rode o Deploy `auth`.

## Trocar o domínio do mini-ID

1. `IDENTITY_ORIGIN` em `ops/deploy/config/production.env`.
2. `routes` em `apps/identity/wrangler.jsonc` e `NEXT_PUBLIC_IDENTITY_BASE_URL` em `apps/identity/.env.production`.
3. Merge. O Deploy atualiza o Auth e a Cloudflare publica as telas no domínio novo.
4. Cada pessoa entra por e-mail e cria uma passkey nova.

## Backup

Os dados do mini-ID são os do Supabase Auth (pessoas, passkeys, apps e consentimentos) e a tabela `private.oauth_client_audience`, que o deploy recria a partir de `oauth-clients.json`. Os backups do banco seguem o plano do projeto no Supabase (Database → Backups).
