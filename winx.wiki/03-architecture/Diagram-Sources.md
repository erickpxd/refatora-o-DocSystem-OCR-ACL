---
title: "Diagramas da wiki"
---

As visões de contexto, contêineres e componentes usam C4-PlantUML. As sequências e atividades usam PlantUML com a mesma paleta. Os fontes ficam em `assets/diagrams/plantuml/` e os PNGs em `assets/diagrams/rendered/`. Em `assets/diagrams/mermaid/` ficam os fontes históricos do Laboratório 3.

A página de contêineres inclui a arte de referência da equipe e o diagrama gerado a partir do fonte PlantUML. Ao revisar essa visão, confira os dois contra o Compose e a política de roteamento. Os diagramas dos laboratórios representam o recorte da atividade.

## Renderizar localmente

Da raiz do clone da wiki, com Java e PlantUML 1.2025.10:

```bash
java -jar /caminho/plantuml.jar -charset UTF-8 -failfast2 -tpng \
  -o ../rendered assets/diagrams/plantuml/*.puml
```

O caminho de saída é relativo ao diretório dos fontes. Os diagramas C4 usam a biblioteca embarcada no PlantUML e o layout Smetana.

[Arquitetura](/03-architecture/Architecture-Overview) · [Contêineres](/03-architecture/C4-Container) · [Sequências](/03-architecture/Sequence-Diagrams)
