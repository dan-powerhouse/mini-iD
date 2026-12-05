# mini-ID

Login dos apps da Powerhouse. Responde **quem é você** (um UUID por pessoa) e **por qual app você entrou**. O que cada pessoa pode fazer em cada app é decidido no próprio app.

| | |
|---|---|
| Endereço | https://id.danpowerhouse.com |
| Emissor dos tokens | `https://yhxvckavuwghgzbqrcxm.supabase.co/auth/v1` |
| Apps que usam | Powerhouse Lab (`lab.danpowerhouse.com`) |

## Pastas

| Pasta | O que é |
|---|---|
| `apps/identity/` | Telas de login, consentimento, conta e admin (Next.js no Cloudflare Workers) |
| `supabase/` | Configuração do Supabase Auth e a migração do banco |
| `ops/deploy/` | Deploy do lado Supabase e lista dos apps (`config/oauth-clients.json`) |
| `ops/tests/` | Testes dos scripts de deploy e do banco |
| `docs/` | Documentação |

## Documentação

- [Arquitetura](docs/ARQUITETURA.md): peças, dados, fluxos de login.
- [Integração](docs/INTEGRACAO.md): como um app passa a usar o mini-ID.
- [Deploy](docs/DEPLOY.md): o que publica o quê, segredos, como conferir.
- [Desenvolvimento](docs/DESENVOLVIMENTO.md): rodar localmente e testar.
- [Operação](docs/OPERACAO.md): admin, passkey perdida, e-mail, revogar apps, emergências.
- [Segurança](SECURITY.md)
