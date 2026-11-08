# Anti-Corruption Layer de OCR

Este pacote é instalado na imagem derivada do Paperless e implementa o entry
point `paperless_ngx.parsers`. Ele protege o legado do contrato externo:

- constrói o multipart e os headers versionados;
- aplica autenticação, timeout, retry e limites de resposta;
- valida request id, schemas e checksums;
- traduz a resposta para o `ParserProtocol` do Paperless;
- mantém feature flag e fallback operacional para o parser legado.

O ACL não é implantado como serviço independente. Seu Dockerfile de integração
é `Dockerfile.paperless`; o serviço remoto está no repositório irmão
`paperless-ocr-service` e o simulador histórico da PoC em `../ocr-mock`.

Os testes contratuais ficam em `../tests` e são executados por
`../scripts/test-poc.sh`.
