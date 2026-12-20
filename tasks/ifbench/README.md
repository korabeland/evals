# IFBench

This direct answer pack contains 100 fixed prompts. It samples proportionally across the seven first-instruction families, using seed `20261220`. The source and verifier revisions are pinned in `source.json`. Prompts are in `data/cases.jsonl`; verifier IDs and arguments are in `data/answers.jsonl`, which the model request never reads.

Install the pinned Python verifier dependencies once with `python3 -m pip install -r requirements-answer-packs.txt`. Then prepare the local NLTK resources once with `python3 -m nltk.downloader punkt_tab stopwords averaged_perceptron_tagger_eng`. Grading makes no resource downloads and needs no network after setup. These tokenizer and tagger resources are loaded from NLTK's standard local data directory.

Run the complete set with `python3 cli.py answer-pack --model <local-model-name> --pack ifbench`. This sends one direct Ollama request per prompt, with temperature zero, and writes only to `results-ifbench.csv`. A complete set is expected to take about 10–30 minutes on a local model, depending on response length and generation speed.

Grading reports strict and loose prompt pass rates, plus strict and loose per-constraint success. It uses the pinned deterministic IFBench checks without a judge. The local patch `sub-bullets-require-parent-bullet` rejects responses with no parent bullets, correcting the pinned verifier's empty-list acceptance. See `LICENSES.md` for attribution and licence terms.
