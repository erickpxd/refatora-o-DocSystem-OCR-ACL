---
title: "Imagens Docker"
---

A stack legada usa a imagem Paperless. O overlay constrói uma imagem baseada em Paperless-ngx 3.2.1 com as ACLs e constrói os serviços em seus repositórios. As imagens independentes possibilitam testar e implantar OCR e Search separadamente.

Em revisões de deploy, confira tags, dependências nativas e saúde após o build. Use `docker compose ps` com os mesmos arquivos e o mesmo projeto usados para subir a stack.

[Dockerfile OCR](https://gitlab.com/jala-university1/cohort-3/PT.CSSD-365.GA.T2.26.M2/SC/winx/paperless-ocr-service/-/blob/c5651bdc2bcd71127ece9d4aa612c458d694f7ec/Dockerfile) · [Dockerfile Search](https://gitlab.com/jala-university1/cohort-3/PT.CSSD-365.GA.T2.26.M2/SC/winx/paperless-search-service/-/blob/7cf94bb856a0f10a01515001ea1c048fd81c4138/Dockerfile) · [Overlay modernizado](https://gitlab.com/jala-university1/cohort-3/PT.CSSD-365.GA.T2.26.M2/SC/winx/capstone-paperless-ngx/-/blob/f250e083092bacbf150166f971945f25bcc2b339/docker/docker-compose.modernized.yml)
