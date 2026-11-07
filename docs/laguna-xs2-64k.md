# Laguna XS.2 64k eval copy

The registry uses `laguna-xs.2:nvfp4-64k`. Create that local tag from the
official `laguna-xs.2:nvfp4` build so its model-level context matches the
64,000-token eval setting. This command is documented for the machine owner;
the review did not run it.

From the repository root, create a Modelfile and then create the Ollama tag:

```sh
cat > Modelfile.laguna-xs2-64k <<'EOF'
FROM laguna-xs.2:nvfp4
PARAMETER num_ctx 64000
EOF
ollama create laguna-xs.2:nvfp4-64k -f Modelfile.laguna-xs2-64k
```

After creation, `/api/show` should report `num_ctx 64000` in the model
parameters. The eval runner requires that value when the model is not resident.
