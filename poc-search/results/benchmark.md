# Resultados da PoC

Dataset: 80 documentos — embedder: `fastembed` — 30 execuções por consulta.

| Métrica | Elasticsearch | PostgreSQL + pgvector |
|---|---|---|
| Indexação (80 docs, inclui embeddings) | 27678.4 ms | 26391.3 ms |

## Consultas

| Consulta | Relevantes no dataset | ES total | ES P@5 | ES p50 (ms) | PG total | PG P@5 | PG p50 (ms) |
|---|---|---|---|---|---|---|---|
| Q1 texto completo | 5 | 10 | 1.0 | 53.36 | 5 | 1.0 | 2.66 |
| Q2 texto + filtros (tag, data) | 9 | 7 | 1.0 | 22.53 | 7 | 1.0 | 3.24 |
| Q3 sem acento | 5 | 15 | 1.0 | 56.9 | 5 | 1.0 | 1.86 |
| Q4 erro de digitação | 10 | 10 | 1.0 | 29.72 | 0 | 0.0 | 0.82 |
| Q5 só filtro (tipo=Contrato) | 10 | 10 | 1.0 | 16.18 | 10 | 1.0 | 1.7 |
| Q6 permissão (user 2) | 4 | 7 | 1.0 | 70.94 | 4 | 1.0 | 2.59 |
| Q7 semântica 'conta de luz' | 5 | 50 | 1.0 | 35.78 | 50 | 1.0 | 7.25 |
| Q8 semântica 'remédio para infecção' | 10 | 50 | 1.0 | 37.82 | 50 | 1.0 | 6.07 |
| Q9 híbrida 'licenciamento Honda Civic' | 10 | 50 | 1.0 | 76.76 | 50 | 1.0 | 8.66 |
| Q10 paginação (pág. 2) | 80 | 80 | 1.0 | 15.91 | 80 | 1.0 | 1.98 |

## Top-3 por consulta

| Consulta | Elasticsearch | PostgreSQL |
|---|---|---|
| Q1 texto completo | Conta de energia elétrica - outubro/2024<br>Conta de energia elétrica - fevereiro/2023<br>Conta de energia elétrica - junho/2024 | Conta de energia elétrica - outubro/2024<br>Conta de energia elétrica - fevereiro/2023<br>Conta de energia elétrica - junho/2024 |
| Q2 texto + filtros (tag, data) | Fatura de internet banda larga - abril/2024<br>Fatura de internet banda larga - agosto/2024<br>Fatura de internet banda larga - maio/2024 | Fatura de internet banda larga - abril/2024<br>Fatura de internet banda larga - agosto/2024<br>Fatura de internet banda larga - maio/2024 |
| Q3 sem acento | Contrato de locação residencial - Rua Bahia, 45<br>Contrato de locação residencial - Rua Bahia, 45<br>Contrato de locação residencial - Rua das Acácias, 120 | Contrato de locação residencial - Rua das Acácias, 120<br>Contrato de locação residencial - Rua Bahia, 45<br>Contrato de locação residencial - Rua Bahia, 45 |
| Q4 erro de digitação | Declaração de Imposto de Renda 2023<br>Declaração de Imposto de Renda 2023<br>Declaração de Imposto de Renda 2024 | — |
| Q5 só filtro (tipo=Contrato) | Contrato de trabalho - Analista de Dados<br>Contrato de trabalho - Desenvolvedor de Software Pleno<br>Contrato de locação residencial - Rua Bahia, 45 | Contrato de trabalho - Analista de Dados<br>Contrato de trabalho - Desenvolvedor de Software Pleno<br>Contrato de locação residencial - Rua Bahia, 45 |
| Q6 permissão (user 2) | Holerite - maio/2024<br>Holerite - novembro/2024<br>Holerite - abril/2023 | Holerite - maio/2024<br>Holerite - abril/2023<br>Holerite - novembro/2024 |
| Q7 semântica 'conta de luz' | Conta de energia elétrica - abril/2024<br>Conta de energia elétrica - outubro/2024<br>Conta de energia elétrica - junho/2024 | Conta de energia elétrica - abril/2024<br>Conta de energia elétrica - outubro/2024<br>Conta de energia elétrica - junho/2024 |
| Q8 semântica 'remédio para infecção' | Receita médica - ibuprofeno 400mg<br>Receita médica - ibuprofeno 400mg<br>Receita médica - ibuprofeno 400mg | Receita médica - ibuprofeno 400mg<br>Receita médica - ibuprofeno 400mg<br>Receita médica - ibuprofeno 400mg |
| Q9 híbrida 'licenciamento Honda Civic' | IPVA 2024 - Honda Civic 2020<br>IPVA 2024 - Toyota Corolla 2019<br>Apólice de seguro auto 2023 | IPVA 2024 - Honda Civic 2020<br>IPVA 2024 - Toyota Corolla 2019<br>IPVA 2023 - Toyota Corolla 2019 |
| Q10 paginação (pág. 2) | IPVA 2024 - Honda Civic 2020<br>Contrato de locação residencial - Rua Bahia, 45<br>Certificado de conclusão - Python para Ciência de Dados | IPVA 2024 - Honda Civic 2020<br>Certificado de conclusão - Python para Ciência de Dados<br>Contrato de locação residencial - Rua Bahia, 45 |

## Autocompletar (/suggest)

| Prefixo | Elasticsearch | PostgreSQL |
|---|---|---|
| `cont` | Conta de energia elétrica - outubro/2024<br>Conta de água e esgoto - março/2024<br>Conta de energia elétrica - fevereiro/2023 (13.18 ms) | Conta de água e esgoto - dezembro/2023<br>Conta de água e esgoto - fevereiro/2024<br>Conta de água e esgoto - março/2024 (3.77 ms) |
| `nota fi` | Nota fiscal - compra de fone Bluetooth JBL<br>Nota fiscal - compra de notebook Dell Inspiron<br>Nota fiscal - compra de cadeira de escritório ergonômica (16.1 ms) | Nota fiscal - compra de cadeira de escritório ergonômica<br>Nota fiscal - compra de fone Bluetooth JBL<br>Nota fiscal - compra de geladeira Brastemp Frost Free (3.66 ms) |
| `certifcado` | Certificado de conclusão - Elasticsearch na prática<br>Certificado de conclusão - Docker e Kubernetes<br>Certificado de conclusão - Python para Ciência de Dados (18.11 ms) | Certificado de conclusão - Docker e Kubernetes<br>Certificado de conclusão - Elasticsearch na prática<br>Certificado de conclusão - Python para Ciência de Dados (4.53 ms) |
