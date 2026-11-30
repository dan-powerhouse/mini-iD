# mini-ID

Identidade do ecossistema mini / Powerhouse. Responde **quem é você** e **por qual aplicativo você entrou** — nada mais.
O que cada um pode fazer é decidido em cada produto (ex.: tabela `operators` do Powerhouse Lab; grants do mini-registry).

Este repositório saiu do [`mini-system`](https://github.com/dan-powerhouse/mini-system) com o histórico de commits preservado.

## O que mora aqui

| Parte | Onde roda | Pasta |
|---|---|---|
| **Frontend** (login, consentimento, conta, admin) | Cloudflare Worker `mini-identity` em **https://id.danpowerhouse.com** | `apps/identity/` |
| **Backend de identidade** = Supabase Auth: usuários, passkeys, servidor OAuth 2.1, clientes OAuth, chaves de assinatura, hook de token | Supabase, projeto `yhxvckavuwghgzbqrcxm` | `supabase/config.toml`, `ops/deploy/` |
| **Migrações do banco** (dono único do projeto Supabase) | Supabase | `supabase/migrations/` |

## Regras

- **Este repo é o único dono do projeto Supabase.** Só ele aplica migrações e muda configuração de Auth. O `mini-system` não publica mais nada no banco.
- **As 28 migrações atuais são exatamente as publicadas** (conferido em 2026-11-30). Não edite migrações antigas; mudanças entram como migração nova.
- **Legado congelado:** as migrações de registry (`registry_*`, `entity_rpc`, `execution_*`, `process_*`, `mcp_*`, `workspace_access`, `oauth_*`) criaram as tabelas do mini-registry, que estão congeladas. Elas continuam aqui só para o histórico bater com o banco. Se o mini-registry voltar a evoluir, ganha um projeto Supabase próprio.
- **Hook de token:** genérico desde `identity_umbrella` — cada app (cliente OAuth) recebe tokens com o próprio endereço (`private.oauth_client_audience`); clientes sem linha ali seguem o caminho antigo do registry.
- **Sem tenant:** o mini-ID é centrado no usuário. Admin do mini-ID é uma marca no usuário e não dá poder em app nenhum. Detalhes e passo a passo para um app novo: [docs/IDENTITY.md](docs/IDENTITY.md).
- **Clientes OAuth:** lista em `ops/deploy/config/oauth-clients.json`.

## Deploy

- **Frontend:** `apps/identity` → Worker `mini-identity`, publicado pela integração GitHub da Cloudflare a cada push na `main` (configuração pública em `apps/identity/.env.production`).
- **Backend:** `ops/deploy/deploy.sh` (manual em *Actions → Deploy*). Os passos 2–3 (Edge Functions) são do registry e ficam no `mini-system`.

## Quem usa o mini-ID

- **Powerhouse Lab** (`lab.danpowerhouse.com`): MCP e futuros apps fazem login aqui; autoridade na tabela `operators` do Lab.
- **mini-registry** (`mini-system`, congelado): MCP em Edge Function, com grants próprios.
