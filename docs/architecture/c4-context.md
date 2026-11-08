# C4 — Nível 1: contexto

```mermaid
C4Context
    title Modernização incremental do Paperless-ngx
    Person(user, "Pessoa usuária", "Envia e pesquisa documentos na SPA")
    System(paperless, "Paperless-ngx", "Sistema legado; UI, API, IAM e coordenação")
    System(ocr, "OCR Service", "Extrai texto e produz PDF pesquisável")
    System(search, "Search Service", "Mantém índice próprio e consulta textual")

    Rel(user, paperless, "Upload e consulta", "HTTP + sessão")
    Rel(paperless, ocr, "Processa documentos via ACL", "REST interno + Bearer")
    Rel(paperless, search, "Indexa/consulta (migração da fase 2)", "REST interno + Bearer")
```

O Paperless permanece como fachada/API Gateway para o navegador. Os serviços
não são expostos ao host e não recebem credenciais do usuário final; recebem
identidade de serviço e continuam sujeitos às decisões de IAM do legado.
