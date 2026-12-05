# Segurança

Relate falhas de forma privada ao dono do repositório. Nunca ponha credenciais em issues.

## Regras

- **Segredos fora do repositório.** Ficam no ambiente `production` do GitHub e nunca são impressos. O CI roda o gitleaks em todo push; a chave publicável do Supabase (`sb_publishable_…`) é pública por natureza e é a única exceção.
- **Apps só por lista.** O registro dinâmico de clientes OAuth fica desligado. Todo app é cliente público com PKCE e está em `ops/deploy/config/oauth-clients.json`.
- **Token de app tem dono.** Cada app recebe `aud` próprio, e todo app confere `iss`, `aud`, `client_id` e a assinatura ([docs/INTEGRACAO.md](docs/INTEGRACAO.md)).
- **Admin sem poder em apps.** A marca `mini_id_admin` só abre a página `/admin` (ver, convidar, bloquear, apagar contas), é conferida no banco a cada chamada e é recusada com token de app.
- **Banco mínimo.** O hook e as funções do admin são `security definer` com `search_path` vazio e sem acesso de `anon`, `authenticated` (exceto a visão do admin) e `service_role`. Nada além disso fica exposto pela API.
- **Contas só por convite.** Cadastro público desligado no Auth (`disable_signup`), conferido a cada deploy. O link por e-mail nunca cria conta.
- **Convite por serviço com token próprio.** `/api/invite` só aceita o token de um serviço da lista, comparado em tempo constante, e registra na conta quem convidou.
- **Login anônimo desligado.**
- **Navegador sem chave secreta.** As telas usam só a chave publicável. A chave secreta (`SUPABASE_SECRET_KEY`) fica só no servidor do Worker `mini-identity` e só é usada em `/admin`, depois de confirmar com o Auth que quem pede é admin.

Administradores do painel do Supabase e donos do banco estão fora dessas garantias: o acesso a eles é a primeira coisa a proteger.
