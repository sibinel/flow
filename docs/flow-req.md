# flow: requisitos iniciais

Agente administrativo para profissionais liberais. O primeiro público é o advogado solo.

## Quem usa

Advogado com carteira própria, dezenas de clientes ativos e processos em mais de um tribunal. A caixa pessoal se mistura com a do escritório. Ele atende, escreve, cobra e ainda responde e-mail e WhatsApp no mesmo dia, sem secretária.

## O que a primeira versão faz

Follow-up de clientes e organização de documentos. A aposta é que isso cobre cerca de 70% do tempo administrativo.

- Lê e-mail e WhatsApp.
- Separa prazo, pedido e arquivo.
- Guarda o documento no cliente certo, e no processo quando a mensagem o citar.
- Deixa o texto do follow-up pronto. O envio só acontece na fila, depois da aprovação.

## Fonte da verdade

Um repositório único, na máquina do advogado. A nuvem guarda uma cópia sincronizada. E-mail e WhatsApp só alimentam esse repositório. Documento, cliente e rascunho do follow-up ficam lá. Nada vive só na conversa.

## Estrutura

Cliente é a raiz. Processo só existe ligado a um cliente. Cliente em prospecção pode ficar sem processo até virar caso.

Mensagem cai primeiro no cliente. Se citar um processo, o agente liga nela. Se não citar, fica pendente até o advogado indicar o processo. O agente não escolhe entre processos do mesmo cliente.

## Identificação

A conta de WhatsApp e a de e-mail podem ser as pessoais. O agente não trata a caixa inteira como trabalho.

- WhatsApp: cliente conhecido pelo número já cadastrado.
- E-mail: cliente conhecido pelo endereço do remetente.
- Número ou remetente novo fica numa fila até o advogado classificar: cliente, prospecção ou pessoal.
- Conversa pessoal não entra no repositório.
- O nome dito na mensagem é o segundo filtro. Se a pessoa se apresenta com um nome diferente do contato ("sou a Maria, do celular do meu marido" ou "sou o João, você não me conhece"), a entrada fica pendente. Não entra na pasta do dono do número ou do e-mail.

## Segurança

O agente nunca envia mensagem sem a aprovação do advogado. Isso vale para WhatsApp, e-mail e qualquer outro canal. Sem aprovação, a mensagem permanece rascunho. Não há exceção por prazo, ciclo ou confiança no destinatário.

Cada cliente fica isolado. O agente nunca usa informação de um cliente para mostrar ou enviar algo a outro. Não há consulta, exemplo, rascunho ou anexo que cruze dados entre clientes.

## Fila do dia

Cada ciclo monta a mesma fila:

- follow-up para aprovar
- documento para arquivar

O padrão é um ciclo de manhã. A faixa do dia, com hora de início, hora de fim e intervalo em minutos, é parametrizada. Um arquivo antigo, com quantidade e horários, continua valendo. O que chega entre um ciclo e outro espera o próximo.
