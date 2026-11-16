# Sample scorecard (Illustrative)

Source: [`playground-results.csv`](../../playground-results.csv), `playground-build` rows dated 2026-11-01 through 2026-11-14. Attempts count rows with a pass or fail outcome. Pass rate is passed attempts divided by scored attempts, rounded to the nearest whole percent. Each row uses Pi. Counts were recomputed from the CSV on this branch.

| Model | Agent setup | Task group | Attempts | Pass rate |
| --- | --- | --- | ---: | ---: |
| `qwen3.8:27b-dflash2-nvfp4-64k` | Pi | Software building | 259 | 76% |
| `qwen3.8:27b-mlx-64k` | Pi | Software building | 180 | 78% |
| `qwen3.6-35b-a3b` | Pi | Software building | 255 | 53% |

The rows show observed results, not a controlled head-to-head experiment. The data spans different run dates and conditions.
