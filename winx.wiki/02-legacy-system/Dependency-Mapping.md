---
title: "Mapeamento de dependências"
---

| Caminho | Dependências | Fronteira para modernização |
| --- | --- | --- |
| Upload | SPA, API, tarefa `consume_file`, broker | API e tarefa continuam no Paperless |
| OCR | Registry, parser raster, OCRmyPDF/Tesseract | Parser externo via entry point, com tradução da ACL |
| Indexação legada | Pipeline de ingestão, índice Tantivy no volume `data` | Escrita local preservada durante a transição |
| Consulta | View de documentos, motor Tantivy, ORM e permissões | ACL de busca decide quais consultas enviar ao serviço |
| Persistência | PostgreSQL e volume `media` | Paperless mantém autoridade sobre o acervo |

[Inventário de integrações](/15-laboratories/Laboratory-03/atividade-1/inventario-integracoes)
