# AI prompts and disclosure

## AI used to build this project

The code, tests, synthetic dataset, documentation and screen recording were produced by Claude (Anthropic) from the assignment PDF. The instruction was the assignment itself with the request to do it. Design choices, bug fixes and evaluation runs were also made by Claude. The submitting candidate should add here what they reviewed, changed and decided.

## AI used by the product

* **Default (`rules`)**: OCR uses Tesseract's neural network. Field extraction is rule-based and calls no language model.
* **`hybrid` and `llm`**: the prompts are in [`docint/prompts.py`](../docint/prompts.py), unchanged at run time. This path was tested only against a simulated provider, **not a live model**, so no LLM accuracy is claimed.
* **Semantic search**: the default is an offline hashing embedder with a small word-group lexicon, not a trained model. An embedding API can be configured; that path was not run.

