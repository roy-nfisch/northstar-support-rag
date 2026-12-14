# Northstar rehearsal narration

Matches the nine-slide `northstar-support-rag.pptx`. Synthetic narration uses Kokoro's `af_heart` voice, not Roy's voice. Only the spoken paragraphs are included in the audio. Quoted cues are for presenting and are not spoken.

Keep the slide animations on slides 2–8. Advance each reveal at the matching point in the narration. The audio does not advance PowerPoint automatically. The video version also animates the cover and closing slide. The PDF is a static companion and shows the final reveal on each slide.

## Audio timing

Approximate slide starts in the regenerated audio. Leave the final seconds for a pause.

| Slide | Start |
| --- | --- |
| 1. Northstar Support RAG | 0:00 |
| 2. An answer I can inspect | 0:14 |
| 3. RAG and full context take different paths | 0:54 |
| 4. The generator was only part of the problem | 1:34 |
| 5. The agent worked inside OpenShell | 2:25 |
| 6. Monitoring the running app | 2:59 |
| 7. Setup took roughly half my project time | 3:23 |
| 8. What I would simplify next | 4:04 |
| 9. Thank you | 4:27 |

Kokoro narration: about 4:31. Click cues are manual and are not part of the audio.

## 1. Northstar Support RAG

> Cue: begin on the cover. The video version reveals the subtitle first.

The right policy paragraph came back as the first search result. My assistant still refused to answer. That became the most useful finding in Northstar, the support assistant I built during the bootcamp.

## 2. An answer I can inspect

> Cue: start with the invoice answer. Click to reveal the password-reset refusal when introducing that example.

Northstar answers questions from a small, fictional support knowledge base. For this invoice question, I get an answer, a source citation, the policy paragraph, and the response time. Local mode works without an OpenAI key. It copies applicable policy text rather than generating a new answer.

But look at the password-reset question. The paragraph saying the link expires after twenty minutes ranked first, above the similarity cutoff. A later word-matching rule did not connect “how quickly” with “expires after twenty minutes.” It rejected the evidence before generation. The policy was there. The application still refused.

## 3. RAG and full context take different paths

> Cue: reveal the RAG checks and generation. Then reveal the full-context route.

I compared two ways to provide evidence. With retrieval augmented generation, or RAG, MiniLM searches the index. The pipeline takes the top five safe paragraphs, checks similarity and applicability, then passes usable evidence to local extraction or OpenAI.

With full context, OpenAI received all twenty-one safe policy paragraphs from ten documents. This skipped retrieval and the local applicability check. That was practical for this small corpus, not necessarily for a much larger knowledge base. So this comparison changes the evidence and the checks, not just the model.

## 4. The generator was only part of the problem

> Cue: reveal the chart first. Reveal the three-of-sixteen callout when explaining which questions reached OpenAI.

These are the same sixteen known questions: thirteen supported questions and three that should be refused. The score measures correct answer-or-refuse decisions.

The original frozen local baseline got six right. GPT five point four mini with RAG also got six. Only three questions actually reached OpenAI. The earlier checks blocked the other thirteen. Changing the generator could not help requests stopped before generation.

With full context, the same mini model got thirteen right, then fifteen on a repeat. GPT six point two Sol got sixteen in one run.

That does not mean perfect answers. One answer cited only one of two expected sources. These were known teaching questions, not a fresh production test. My takeaway was to inspect the whole answer path, not assume a better model would fix it.

## 5. The agent worked inside OpenShell

> Cue: reveal the sandbox, then its credential note.

I also continued exploring OpenShell. Codex Desktop ran in a Tart Mac virtual machine. Its project tools ran through SSH inside a separate OpenShell Linux sandbox, with file and network policies controlling access.

The host gateway kept the real provider tokens. Inside, the agent received placeholders and could use the permissions I had approved. Keeping a token hidden did not make the agent read-only. An allowed push or AI request was still possible.

## 6. Monitoring the running app

> Cue: reveal the monitoring callouts beside the dashboard.

The app, Prometheus and Grafana ran natively inside the sandbox. I opened the dashboard through SSH forwarding and sent forty real local demo requests, without paid OpenAI calls.

These panels show requests, server latency and answer outcomes. They show runtime behaviour. They do not tell me whether an answer is correct. That is what the evaluation checks.

## 7. Setup took roughly half my project time

> Cue: reveal the incident steps in order, then the outcome.

By my estimate, setup and debugging took roughly half my project time. We had SSH and key problems, GitHub authentication failures, a stuck desktop VM, and apps that would not open. Debugging went back and forth between agents.

One confusing example: fresh SSH could read GitHub, while the remote Codex chat still got an authentication error. Reconnecting was not enough. Stopping only the stale Codex server and worker restored access. The app stayed running. Credentials and policy stayed unchanged.

A later Tart desktop freeze was a separate incident. We restarted Tart, not the OpenShell services.

## 8. What I would simplify next

> Cue: reveal VM sizing, then easier policy deployment.

Next time, I would size the VM for the app and monitoring before coding. I would make the reviewed YAML policy easier to deploy, with a repeatable bootstrap and checks for SSH, credentials and actual tool access.

Northstar gave me a working interface, useful evaluation findings, and a clearer view of the engineering around an AI application.

## 9. Thank you

> Cue: show the closing text and links. The video version reveals them first. Do not read the URLs aloud.

Thank you. The repository and OpenShell documentation are linked here.
