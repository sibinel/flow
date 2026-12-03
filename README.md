# Flow

## Conta de e-mail

A conta fica em `email.json`, na pasta de dados do Flow (no macOS,
`~/Library/Application Support/Flow`).

**Com senha** (Gmail com senha de app, provedores que ainda aceitam senha):

```json
{
  "user": "voce@gmail.com",
  "password": "senha-de-app",
  "imap_host": "imap.gmail.com",
  "imap_port": 993,
  "smtp_host": "smtp.gmail.com",
  "smtp_port": 465
}
```

**Com a conta Microsoft** (Outlook.com, Hotmail, Live):

```json
{
  "user": "voce@hotmail.com",
  "auth": "microsoft",
  "imap_host": "outlook.office365.com",
  "imap_port": 993,
  "smtp_host": "smtp-mail.outlook.com",
  "smtp_port": 587
}
```

Depois de salvar o arquivo, clique em **Entrar com a Microsoft** na janela do
Flow. O navegador abre na conta do `email.json`; aprove o acesso e volte ao
Flow. O token fica em `microsoft.json`, na mesma pasta, legível só pelo seu
usuário, e é renovado sozinho.

Quem usa o Flow não precisa de nada no Azure. O registro abaixo é feito uma
vez, por quem gera o app.

## Registrar o Flow na Microsoft (uma vez, por quem gera o app)

A Microsoft só entrega token a um app registrado. O registro gera o
`client_id`, que identifica o Flow, e não o usuário. Ele não é segredo: num app
desktop, quem protege o login é o PKCE (uma senha de uso único que o Flow cria
a cada login).

1. Entre em <https://entra.microsoft.com> com uma conta Microsoft. Se a conta
   não tiver um diretório, crie uma conta gratuita do Azure: ela cria o
   diretório.
2. Vá em **Aplicativos > Registros de aplicativo > Novo registro** e preencha:
   - **Nome:** `Flow`;
   - **Tipos de conta com suporte:** *Somente contas pessoais da Microsoft*
     (o Flow entra pelo endereço `consumers`, que só aceita esse tipo);
   - **URI de redirecionamento:** deixe em branco por enquanto.
3. Clique em **Registrar** e copie o **ID do aplicativo (cliente)**.
4. Em **Manifesto**, acrescente o retorno em `127.0.0.1` à lista
   `replyUrlsWithType` e salve:

   ```json
   "replyUrlsWithType": [
     { "url": "http://127.0.0.1", "type": "InstalledClient" }
   ]
   ```

   O portal não aceita `http://127.0.0.1` pela tela de Autenticação; pelo
   manifesto, sim. A porta não entra no endereço: a Microsoft aceita qualquer
   porta em `127.0.0.1`, e o Flow escolhe uma livre a cada login.
5. Em **Autenticação**, deixe **Permitir fluxos de cliente público** em *Sim* e
   salve.
6. Não é preciso adicionar permissões em **Permissões de API**. O Flow pede
   leitura do IMAP, envio pelo SMTP e acesso contínuo (`offline_access`) na
   hora do login, e a pessoa aprova na tela da Microsoft.
7. Cole o ID em `CLIENT_ID`, em `src/flow/microsoft.py`, e gere o app de novo
   (`scripts/build_app.sh`).

Sem o `CLIENT_ID`, o botão avisa "O Flow está sem o client_id da Microsoft" e
não abre o navegador. Para testar outro registro sem gerar o app, ponha
`"client_id": "..."` no `email.json`: ele vale no lugar do embutido.

**Tela "não verificado".** Enquanto o editor do app não for verificado, a
Microsoft mostra o aviso na aprovação, mas a conta pessoal ainda consegue
aprovar. Para tirar o aviso, faça a verificação de editor em **Identidade
visual e propriedades**, com uma conta do Microsoft Partner Network.

**Erros comuns no login:**

- `AADSTS50011`: o retorno não está no manifesto (passo 4);
- `AADSTS700016` ou `unauthorized_client`: o `client_id` está errado ou o
  tipo de conta não é *contas pessoais* (passo 2);
- `AADSTS7000218`: falta permitir fluxos de cliente público (passo 5);
- `invalid_grant` na renovação: o acesso foi revogado ou expirou; clique de
  novo em **Entrar com a Microsoft**.
