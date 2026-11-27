# Direto

![Python](https://img.shields.io/badge/Python-3.11+-3776AB?logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-009688?logo=fastapi&logoColor=white)
![SQLite](https://img.shields.io/badge/SQLite-003B57?logo=sqlite&logoColor=white)
![Licença MIT](https://img.shields.io/badge/licen%C3%A7a-MIT-green)
![Feito com Claude Code](https://img.shields.io/badge/feito%20com-Claude%20Code-D97757)

**Automações de Instagram self-hosted, gratuitas e open source.**
Quem comenta uma palavra-chave no seu post recebe automaticamente uma mensagem no Direct, com link, botão, pedido para seguir e coleta de e-mail.

Feito para uso pessoal: você instala, você controla, sem mensalidade e sem limite mensal de mensagens.

> 🤖 **Desenvolvido com [Claude Code](https://claude.com/claude-code)**, o assistente de programação da Anthropic.
> Veja em [Como este projeto foi feito](#como-este-projeto-foi-feito) o que foi feito pela IA e o que foi feito por mim.

![Painel do Direto](docs/painel.png)

> Usa **somente a API oficial da Meta**. Não pede a senha do seu Instagram e não usa robô de navegador. Ferramentas desse tipo são o que causa banimento de contas.

---

## Sumário

- [Status do projeto](#status-do-projeto)
- [Como este projeto foi feito](#como-este-projeto-foi-feito)
- [Recursos](#recursos)
- [Como funciona](#como-funciona)
- [Instalação](#instalação)
- [Como usar](#como-usar)
- [Posts impulsionados e volume de envios](#posts-impulsionados-e-volume-de-envios)
- [Segurança](#segurança)
- [Perguntas frequentes](#perguntas-frequentes)
- [Próximos passos](#próximos-passos)
- [Estrutura do código](#estrutura-do-código)
- [Licença](#licença)

---

## Status do projeto

| Etapa | Situação |
|---|---|
| Código do sistema (painel, fila, automações, segurança) | ✅ Concluído |
| Testes automáticos (15 testes) | ✅ Passando |
| Fluxo completo validado no modo teste (simulador) | ✅ Validado |
| **Fase 1** — Instalação real: endereço HTTPS, app na Meta, conexão com a conta | ⏳ Em andamento |
| **Fase 2** — Análise do App pela Meta (Acesso Avançado + Verificação da Empresa) | ⏳ Pendente |

### Fase 1: instalação e primeiro teste real

Configurar o endereço HTTPS, criar o app na Meta, conectar a conta, configurar os webhooks e testar com uma publicação real.
O passo a passo completo está em [Instalação](#instalação).

### Fase 2: liberação pela Meta

Pela documentação da Meta, para receber avisos de comentários o app precisa:

- estar no modo **Live**;
- ter **Acesso Avançado** às permissões de comentários e mensagens, obtido pela **Análise do App**;
- passar pela **Verificação da Empresa**.

Enquanto isso não acontece, o sistema funciona apenas com contas que têm função no app (administradora e testadores).

### Importante: como funciona a aprovação

O Direto é **self-hosted**: cada pessoa roda a própria cópia, com **o próprio app na Meta**.

- A aprovação da Meta libera **o seu app** a responder qualquer pessoa que comente **no seu Instagram**.
- Quem baixar este código cria o próprio app na Meta e passa pela própria análise. O código é compartilhado; a aprovação é individual.
- Este projeto **não** é um serviço (SaaS) em que várias pessoas conectam as contas delas no mesmo servidor.

---

## Como este projeto foi feito

Este projeto foi desenvolvido com o **[Claude Code](https://claude.com/claude-code)**, assistente de programação com IA da Anthropic, como parte dos meus estudos de Python e automação.

**O que eu fiz:**
- defini o problema e os requisitos: automação gratuita, uso individual, segurança e volume para posts impulsionados;
- usei como referência ferramentas do mercado (como o CreatorFlow) para decidir os recursos;
- instalei, configurei e testei o sistema no meu computador, validando o fluxo no simulador;
- conduzi a integração com a Meta (app, permissões, webhooks e análise).

**O que o Claude Code fez:**
- pesquisou a documentação oficial da Meta (limites, regras de resposta privada, webhooks);
- propôs a arquitetura e escreveu o código, os testes e esta documentação;
- explicou cada parte do código, com comentários em português, para eu entender o que faz e por quê.

**O que aprendi:** ambientes virtuais em Python, variáveis de ambiente e segredos (`.env`), webhooks, filas com limite de envio (rate limit), hash de senha, criptografia, proteção CSRF e testes automatizados com `pytest`.

---

## Recursos

- **Comentário → Direct**: em uma publicação específica, na próxima publicação ou em todas.
- **Resposta ao Story**: quem responde ou reage ao seu Story recebe a mensagem.
- **Palavra-chave no Direct**: funciona como um atendimento automático de perguntas frequentes.
- **Resposta pública no comentário**: até 5 variações, sorteadas para não parecer robô.
- **Mensagem de abertura com botão**: aumenta a entrega e libera as próximas etapas.
- **Pedir para seguir** o perfil antes de liberar o link.
- **Coletar e-mail** antes de liberar o link.
- **Variações da mensagem final**, também sorteadas.
- **Link rastreado**: conta quantas pessoas clicaram.
- **Contatos**: lista de quem interagiu, com busca e exportação em CSV.
- **Reprocessar comentários antigos**: responde quem comentou antes de a automação existir (até 7 dias).
- **Fila inteligente**: respeita o limite da Meta, pausa e retoma sozinha, sem perder mensagens.
- **Modo teste** com simulador: experimente tudo sem enviar nada ao Instagram.

## Como funciona

```
Alguém comenta "QUERO"
   │
   ├─► (opcional) resposta pública no comentário: "Te enviei no Direct! 💌"
   │
   └─► 1ª mensagem no Direct
          ├─ abertura com botão  → pessoa toca no botão
          ├─ pedir para seguir   → o sistema confere se ela segue
          ├─ pedir e-mail        → o sistema valida o e-mail
          └─ mensagem final com o link rastreado
```

Todas as etapas do meio são opcionais. Sem elas, a pessoa recebe o link direto.

**Por que existe a mensagem de abertura?** A Meta permite enviar **uma única mensagem** por comentário. Quando a pessoa toca no botão, ela "responde", e isso abre uma janela de 24 horas em que podemos continuar a conversa (pedir para seguir, pedir e-mail, mandar o link).

---

## Instalação

### Requisitos

- Python 3.11 ou superior
- Uma conta do Instagram **Profissional** (Empresa ou Criador de conteúdo)
- Um endereço **HTTPS público** para receber os avisos da Meta (veja a etapa 3)

### 1. Baixar e instalar

```bash
git clone https://github.com/SEU-USUARIO/direto.git
cd direto

python -m venv .venv
# Windows:      .venv\Scripts\activate
# Mac/Linux:    source .venv/bin/activate

pip install -r requirements.txt
```

### 2. Configurar o `.env`

```bash
cp .env.example .env          # no Windows: copy .env.example .env
python -m app.cli chaves      # gera 3 chaves secretas
python -m app.cli senha       # cria a senha do painel (mínimo 12 caracteres)
```

Copie as linhas que esses comandos mostram para dentro do arquivo `.env`.

> O `.env` guarda seus segredos. Ele já está no `.gitignore` e **nunca** deve ser enviado ao GitHub.

### 3. Testar no seu computador (modo teste)

No `.env`, deixe:

```
DRY_RUN=true
COOKIE_SECURE=false
```

Inicie:

```bash
uvicorn app.main:app --port 8000
```

Abra **http://localhost:8000**, entre com seu usuário e senha e siga a seção [Como usar](#como-usar). No modo teste nada é enviado ao Instagram: tudo aparece em **Atividade** com a etiqueta `[TESTE]`.

### 4. Colocar no ar com HTTPS

A Meta só envia avisos (webhooks) para um endereço HTTPS público. Duas opções:

**Opção A: Cloudflare Tunnel (grátis), num computador que fica ligado**

```bash
cloudflared tunnel --url http://localhost:8000
```

O comando gera um endereço `https://...trycloudflare.com`. Esse endereço muda a cada vez; para um endereço fixo, crie um túnel nomeado na sua conta Cloudflare.

**Opção B: servidor (VPS) com Docker**

```bash
docker compose up -d --build
```

Coloque um proxy HTTPS (Caddy ou Nginx) na frente da porta 8000.

Depois, no `.env`:

```
BASE_URL=https://seu-endereco
COOKIE_SECURE=true
DRY_RUN=false
PRIVACY_NAME=Nome do seu perfil
PRIVACY_CONTACT=seu-email@exemplo.com
```

A partir daqui, acesse o painel pelo endereço https.

### 5. Criar o app na Meta

1. Acesse [developers.facebook.com](https://developers.facebook.com) → **Meus apps** → **Criar app** e escolha o caso de uso de Instagram (gerenciar mensagens e conteúdo).
2. Em **Instagram → Configuração da API com login do Instagram**:
   - adicione sua conta profissional e **gere o token de acesso**;
   - permissões: `instagram_business_basic`, `instagram_business_manage_comments`, `instagram_business_manage_messages`.
3. Em **Configurar webhooks**:
   - **URL de callback:** `https://seu-endereco/webhook`
   - **Token de verificação:** o valor de `WEBHOOK_VERIFY_TOKEN` do seu `.env`
   - assine os campos `comments`, `messages` e `messaging_postbacks`.
4. Copie a **chave secreta do app do Instagram** para `META_APP_SECRET` no `.env` e reinicie o Direto.
5. No app do Instagram (celular): **Configurações → Mensagens e respostas a stories → Controles de mensagens → Ferramentas conectadas → Permitir acesso às mensagens**. A conta precisa ser **pública**.
6. Em **Configurações do app → Básico**: informe a URL da política de privacidade (o Direto já tem uma pronta em `https://seu-endereco/privacidade`), escolha categoria e ícone e mude o app para **Live**.

> ⚠️ **Acesso Avançado:** sem a Análise do App, a Meta só entrega eventos de pessoas com função no app (você e testadores cadastrados). Para responder **qualquer pessoa**, envie o app para **Análise do App** e solicite Acesso Avançado às permissões de comentários e mensagens. A Meta pede descrição de uso, um vídeo mostrando o sistema funcionando e a Verificação da Empresa. Veja a [Fase 2](#fase-2-liberação-pela-meta).

### 6. Conectar no painel

Em **Configurações**:

1. Cole o token e clique em **Salvar token**. Ele é guardado criptografado.
2. Clique em **Testar conexão**: deve aparecer "Conectado como @seuperfil".
3. Clique em **Inscrever conta nos webhooks**.
4. No painel da Meta, na seção de webhooks, clique em **Testar** ao lado de `comments`. Se aparecer um registro em **Atividade**, a ligação entre a Meta e o seu sistema está funcionando.

O token é renovado automaticamente a cada 30 dias.

### 7. Primeiro teste real

Crie uma automação ligada a uma publicação real e comente a palavra-chave usando **outra conta** (o sistema ignora comentários da própria conta). Acompanhe em **Atividade**. Se nada chegar, o motivo mais provável é a falta de Acesso Avançado ([Fase 2](#fase-2-liberação-pela-meta)).

---

## Como usar

![Tela de automação](docs/automacao.png)

### Criar uma automação de comentário

Em **Automações → + Comentário → DM**:

**1. Gatilho**

| Campo | O que colocar |
|---|---|
| Nome interno | Só para você identificar. Ex.: "E-book grátis". |
| Em quais publicações? | **Todas**: qualquer post, atual ou futuro (melhor para posts impulsionados). **Específica**: escolha pela miniatura. **Próxima**: vale para o próximo post que você publicar. |
| Como identificar | **Contém**: "eu quero!!" aciona "quero". **Exatamente**: só "quero". **Qualquer comentário**: todo comentário aciona. |
| Palavras-chave | Separadas por vírgula, até 20. Acentos e maiúsculas são ignorados: "QUERÓ" = "quero". |

**2. Resposta pública** (opcional): uma por linha, até 5. Use `{usuario}` para marcar a pessoa.

```
Te enviei no Direct! 💌
Acabei de mandar, confere lá {usuario} 😊
```

**3. Etapas antes do link** (todas opcionais):

- **Mensagem de abertura com botão**: recomendada. Ex.: "Oi! Toque no botão para receber 👇", botão "Quero receber".
- **Pedir para seguir**: o sistema confere se a pessoa segue. Se não seguir, lembra até 2 vezes.
- **Pedir e-mail**: o sistema valida. Se o texto não for um e-mail, pede de novo até 2 vezes.

**4. Mensagem final**

- **Link de destino**: o endereço real (PDF, site, loja). O Direto troca por um link rastreado.
- **Mensagem**: use `[LINK]` onde o link deve aparecer. Para criar variações, separe com uma linha contendo só `---`:

```
Aqui está o seu material: [LINK]
---
Prontinho! Baixe aqui 👉 [LINK]
```

- **Não repetir para a mesma pessoa por (horas)**: evita que alguém que comenta várias vezes receba várias mensagens. Padrão: 24 horas.

Clique em **Salvar automação**. Ela já começa ativa.

### Testar antes de publicar (modo teste)

Com `DRY_RUN=true`, a **Visão geral** mostra um **Simulador**:

1. Escolha **Comentário**, usuário `maria`, texto `quero` → **Simular**.
2. Em **Atividade** aparecem a resposta pública e a mensagem de abertura.
3. Volte e simule uma **Mensagem no Direct** do mesmo usuário `maria` com o texto `ok` (como se ela tocasse no botão).
4. Se pediu e-mail, simule outra mensagem com `maria@email.com`.
5. A mensagem final com o link aparece em **Atividade**, e a Maria aparece em **Contatos**.

### Outras automações

- **+ Resposta ao Story**: use "Qualquer mensagem/reação" para responder todo mundo que reagir, ou palavras-chave.
- **+ Palavra-chave no Direct**: ex.: quem mandar "catálogo" no Direct recebe o link do catálogo.

### Responder quem comentou antes

Se você criou a automação depois que o post já tinha comentários, em **Automações** clique em **Reprocessar antigos** (aparece em automações de publicação específica). O sistema responde comentários dos **últimos 7 dias** que ainda não foram atendidos.

### Acompanhar resultados

- **Visão geral**: mensagens nas últimas 24h, fila, cliques, contatos, e-mails e a capacidade usada na última hora.
- **Atividade**: cada envio com status (na fila, enviado, falhou) e o motivo de falhas. O botão **Reenviar falhas** devolve à fila o que falhou.
- **Contatos**: busca por usuário ou e-mail e **Exportar CSV** (abre no Excel e no Google Planilhas).

### Pausar, editar e excluir

Em **Automações**: **Pausar/Ativar**, clique no nome para editar, ou **Excluir**.

---

## Posts impulsionados e volume de envios

- Limite oficial da Meta: **750 respostas privadas por hora** por conta. O Direto usa **700** por padrão, para ter margem (ajustável em `PRIVATE_REPLIES_PER_HOUR`, máximo 750).
- **Não há limite mensal.** O único teto é o da Meta.
- Se o post receber mais comentários do que o limite, eles ficam na **fila** e saem nas horas seguintes, desde que dentro de **7 dias** do comentário (regra da Meta).
- Se a Meta sinalizar limite atingido, a fila pausa 15 minutos e retoma sozinha.
- A Meta avisa que comentários em posts impulsionados podem chegar **duplicados**. O Direto descarta duplicados automaticamente.
- Para posts impulsionados, use **"Todas as publicações"**: o anúncio pode ter um ID diferente do post original.

## Segurança

- Painel com usuário e senha (hash scrypt) e bloqueio de 15 minutos após 5 tentativas erradas.
- Cookie de sessão assinado, `HttpOnly`, `SameSite=Strict` e `Secure`.
- Proteção CSRF em todos os formulários.
- Webhook só aceita chamadas **assinadas pela Meta** (HMAC-SHA256 com o App Secret).
- Token do Instagram **criptografado** no banco (Fernet).
- Cabeçalhos de segurança: CSP sem scripts inline, proibição de iframe, `nosniff`, sem referrer.
- Exportação CSV protegida contra injeção de fórmulas.
- Segredos apenas no `.env`, fora do repositório.

**Boas práticas:** use uma senha forte e exclusiva, mantenha `COOKIE_SECURE=true` em produção e não compartilhe o `.env` nem o arquivo `data/direto.db`.

## Perguntas frequentes

**Comentei no meu próprio post e nada aconteceu.**
É intencional: o Direto ignora comentários da sua própria conta. Teste com outra conta (cadastrada como testadora do app, enquanto ele estiver em modo desenvolvimento).

**A pessoa comentou, mas não recebeu.**
Veja em **Atividade**. Causas comuns: a pessoa já recebeu nas últimas 24h; a palavra-chave não bateu; a automação está pausada ou ligada a outra publicação; o app ainda está em modo desenvolvimento e a pessoa não é testadora.

**Aparece "Janela de 7 dias expirou".**
A Meta só permite a resposta privada até 7 dias após o comentário.

**Posso mandar mensagem para quem não interagiu comigo?**
Não. A Meta só permite mensagens para quem comentou, respondeu um Story ou escreveu no Direct. Isso protege sua conta.

**O token expira?**
Tokens de longa duração valem 60 dias. O Direto renova automaticamente a cada 30. Se aparecer erro de token em **Atividade**, gere um novo no painel da Meta e cole em **Configurações**.

## Próximos passos

- [ ] Concluir a Fase 1 com um teste real
- [ ] Concluir a Análise do App (Fase 2)
- [ ] Endereço fixo (túnel nomeado ou servidor próprio)
- [ ] Envio da mensagem final com botão de link
- [ ] Gráfico de envios e cliques por dia

## Rodar os testes

```bash
pip install -r requirements-dev.txt
python -m pytest -q
```

## Estrutura do código

```
app/
  config.py     configurações lidas do .env
  db.py         banco SQLite (tabelas e utilitários)
  security.py   senha, CSRF, assinatura do webhook, criptografia
  instagram.py  chamadas à API oficial
  engine.py     regras: palavra-chave, etapas do fluxo, duplicados
  worker.py     fila de envios e controle de limite por hora
  main.py       rotas do painel, webhook e links rastreados
  cli.py        gerar senha e chaves
templates/      páginas do painel (Jinja2)
static/         CSS e JavaScript
tests/          testes automáticos
docs/           imagens do README
```

## Licença

[MIT](LICENSE).

Desenvolvido por **Camila Alves** com **[Claude Code](https://claude.com/claude-code)**. Use, modifique e compartilhe à vontade.

Este projeto não tem relação com a Meta ou o Instagram. Use de acordo com os [Termos da Plataforma Meta](https://developers.facebook.com/terms).
