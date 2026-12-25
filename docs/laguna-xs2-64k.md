# Laguna XS.2 with a 64,000-token context

The published Laguna XS.2 rows name the tag `laguna-xs.2:nvfp4-64k`. That tag is a local copy of the official `laguna-xs.2:nvfp4` build with its context size set to 64,000 tokens, so you cannot download it. To repeat those runs, make the same copy.

MLX models ignore the context size sent with each request, so the size must be set in the copy itself. Write a Modelfile and create the copy:

```sh
cat > Modelfile.laguna-xs2-64k <<'EOF'
FROM laguna-xs.2:nvfp4
PARAMETER num_ctx 64000
EOF
ollama create laguna-xs.2:nvfp4-64k -f Modelfile.laguna-xs2-64k
```

Then add the model to your settings file, `~/.config/evals/settings.toml`:

```toml
[models."laguna-xs.2"]
tag = "laguna-xs.2:nvfp4-64k"
backend = "local"
context_length = 64000
max_tokens = 49152
thinking = "on"
```

`ollama show laguna-xs.2:nvfp4-64k` should list `num_ctx 64000` under its parameters. The runner checks that value before it uses a model that is not loaded yet.
