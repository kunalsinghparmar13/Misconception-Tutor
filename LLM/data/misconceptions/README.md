# Misconception library for RAG

`LLM/tutor_agents/retrieval.py` searches this library to suggest named misconceptions to the Explainer.
The built-in entries (fraction bugs M1-M5, common Python bugs) are in that file and always work.

For the full maths library, add the Eedi competition files here (2,587 named misconceptions):

    kaggle competitions download -c eedi-mining-misconceptions-in-mathematics -p LLM/data/misconceptions
    cd LLM/data/misconceptions && unzip eedi-mining-misconceptions-in-mathematics.zip misconception_mapping.csv train.csv

You must have joined the competition on Kaggle and accepted its rules. The CSVs are gitignored: the
competition terms do not allow redistributing the data. Set `TUTOR_RAG=0` to turn retrieval off.
