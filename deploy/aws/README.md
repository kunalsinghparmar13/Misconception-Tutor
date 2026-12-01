# Tutor model on AWS (starts on demand)

The fine-tuned model (Gemma 4 E4B + your LoRA adapter, served by llama.cpp) runs on one GPU instance
in **ap-south-1 (Mumbai)**. The instance is stopped when nobody uses the tutor and starts by itself
when someone does.

```
tutor (Flask)  ──HTTPS──▶  Lambda function URL  ──HTTPS──▶  EC2 g4dn.xlarge (T4 GPU)
LLM_BACKEND_URL            misconception-tutor-wake          nginx :443 → llama-server :8080
                           checks the token,                 stops itself after 20 idle minutes
                           starts the instance
```

## What happens

| Moment | What you see |
|---|---|
| Learner opens the tutor | The page calls `/api/model/wake`, so a stopped GPU starts booting straight away. The header pill says "Waking up…". |
| First question while it boots | Cards show "Waking model…"; the question runs automatically once the model answers (about 2-3 minutes from stopped). |
| While in use | Normal speed. |
| 20 minutes with no questions | The instance shuts itself down (stopped, not deleted). Header says "Sleeping · wakes on your question". |

The very first boot after launch takes about 20-30 minutes once, because it builds llama.cpp,
downloads the 4-bit base model and converts the adapter. Later boots only load the model.

## AWS resources

| Resource | Name |
|---|---|
| S3 bucket (private) | `misconception-tutor-model-446241390162` (adapter files under `adapter/`, Lambda code under `lambda/`) |
| Token (SSM SecureString) | `/misconception-tutor/llm-token` — the `LLM_BACKEND_TOKEN` value |
| Security group | `misconception-tutor-model` (`sg-07519bcc66a6a91f8`), HTTPS 443 only, no SSH |
| Instance role / profile | `misconception-tutor-model-instance` (read the token and adapter; Session Manager for debugging) |
| Lambda | `misconception-tutor-wake`, role `misconception-tutor-wake-lambda`; can start only instances tagged `Name=misconception-tutor-model` |
| Lambda URL (`LLM_BACKEND_URL`) | `https://hazlmeqabtykvagmq3osk26y5q0pmtjw.lambda-url.ap-south-1.on.aws` |
| GPU instance | `g4dn.xlarge`, Deep Learning Base OSS Nvidia Driver GPU AMI (Ubuntu 22.04), 75 GB gp3, set up by `user_data.sh` |

The GPU instance needs the "Running On-Demand G and VT instances" quota in ap-south-1 to be at least 4
(requested on 2026-11-09).

## Cost

- **GPU:** billed per second only while the instance runs. `g4dn.xlarge` is roughly US$0.5-0.6 per hour
  in Mumbai (check current pricing). Stopped hours cost nothing for compute.
- **Disk:** the 75 GB gp3 volume is billed all month, running or stopped (about US$6-7/month).
- **Public IPv4:** billed only while the instance runs.
- Lambda, S3 and SSM costs are a few cents a month at tutor scale.

## Debugging

- Setup log on the instance: `/var/log/tutor-setup.log`.
- Open a shell without SSH: EC2 console → the instance → Connect → Session Manager.
- Services: `systemctl status tutor-llm nginx tutor-idle.timer`; model log: `journalctl -u tutor-llm`.
- Lambda logs: CloudWatch log group `/aws/lambda/misconception-tutor-wake`.

## Changing the idle time

Edit `IDLE_MINUTES` in `user_data.sh` for new instances, or on a running instance edit the number in
`/opt/tutor/idle-stop.sh` (it is checked every minute).
