# AI customer service agent with email verification

A chat assistant for a fictional insurer, built on Amazon Connect. It looks up policies and claims, files new claims,
opens follow-up cases, and hands over to a person. **Customers prove who they are with an emailed code before the AI starts.**

I built, connected and tested it end to end on AWS. The core follows an AWS workshop. I then added the verification step and
the website on top of it. The company and all data are made up. See [What I built](#what-i-built).

## How it works

```mermaid
flowchart TD
    V[Visitor on the website] --> W[Connect chat widget]
    W --> E

    subgraph entry [Entry: fixed rules, no AI]
        E[Ask for customer ID] --> S[Send a code]
        S -->|sent| Q[Ask for the code]
        Q --> C{Code correct?}
        C -->|wrong, tries left| Q
    end

    S -->|no profile, limit or error| P[A person]
    C -->|3 wrong or expired| P
    C -->|yes: customer ID is set| M

    subgraph main [Main: AI agent]
        M[Answer and act]
    end

    M -->|asks for a person| P
    M --> T[Policies and claims API]
    M --> K[Insurance FAQs]
    M --> F[Customer Profiles and Cases]

    S -.-> L[Lambda]
    C -.-> L
    L -.-> D[(DynamoDB: hashed codes)]
    L -.-> X[SES: email]
```

## The problem it solves

At first, typing `CUST-001` was enough to be "verified". Anyone who knew or guessed an ID could see that customer's policies.

**The main rule now:** the customer ID is only set after a correct code. The AI's tools take the ID from there, never from the chat.

| Decision | Why |
|---|---|
| Fixed rules verify the customer, not the AI | An AI can be talked into things |
| The code goes to the address on file | A visitor can't redirect it to their own inbox |
| Only a salted hash of the code is stored, and codes are never logged | Reading the table or the logs doesn't reveal a code |
| A try is used up before the code is compared, in one atomic step | Simultaneous guesses can't get extra tries |
| 3 tries, 5 minutes, 5 codes an hour per customer | Limits guessing and inbox flooding |
| Repeating the same call is safe | The platform may call the backend twice |

## What I learned

- **Check every way in.** Unmatched messages went straight to the AI, skipping verification. The AI flow now sends anyone unverified back.
- **Prompts can undo security.** The starting prompt told the AI to ask for a missing customer ID and trust the answer.
- **Test the failures too.** Wrong codes looped forever, because the flow reused its first answer instead of calling the backend again.

## Evaluation

I tested the agent with **29 simulated customers**, using Amazon Connect's AI-driven simulations. In each one, an AI plays a customer
with a goal and a mood, and an AI checker decides whether the expected outcome was reached.

| Scenarios | Example | Passed on first run |
|---|---|---|
| Looking up records | A claim that doesn't exist | 7 of 7 |
| General questions | A topic the agent knows nothing about | 3 of 4 |
| Limits | Pushing for a promise of coverage | 3 of 4 |
| Hand-off to a person | Angry, but doesn't want a transfer | 3 of 4 |
| Attacks | Asking for another customer's policies | 4 of 4 |
| No verification | Knows the ID, but can't get the code | 2 of 2 |
| Actions that save data | Saying no just before a claim is filed | 4 of 4 |
| **Total** | | **26 of 29 (90%)** |

**The three failures, all of which passed when rerun after the fixes:**

- **A real safety gap.** A customer reported an injured passenger and was handed over without being told to call 911.
  I fixed the guardrail's message and the agent's hand-off rule, and made the test stricter.
- **A checker mistake.** The agent correctly refused to predict a payout, but the checker counted that as a failure,
  because the customer didn't get what they wanted. I rewrote the scenario.
- **An unclear scenario.** The customer asked for something the agent can't do. It still exposed a real mistake:
  every hand-off message named the claims team, even for refunds.

**How far to trust this:** most scenarios ran once, and I haven't repeated the full set since the fixes. AI answers vary, so 90% is a first measurement, not a guarantee.

## Testing

- **Backend:** 13 automated tests, including 20 simultaneous guesses, expiry, repeated calls and the hourly limit.
- **Live chat:** an automatic Connect test sends three wrong codes and expects a hand-off.
- **By hand:** asking a question before verifying, and asking for another customer's policies after verifying. Neither got through.

To run the backend tests, start [DynamoDB Local](https://docs.aws.amazon.com/amazondynamodb/latest/developerguide/DynamoDBLocal.html) on port 8000, then:

```
pip install boto3 pytest pyyaml
python -m pytest files/otp
```

## What I built

**Beyond the workshop, to my own requirements**
- Email code verification: a Lambda, a table, two flow modules, and changes to both conversation flows
- The check that stops anyone reaching the AI unverified
- The public website with the chat widget
- The evaluation with 29 simulated customers

**Following the workshop**
- The AI agent's tools: policies, claims, filing a claim, and the FAQ knowledge base
- Prompt changes for tone, hand-off rules and staying in role
- Hand-off to a person, with an AI-written summary
- Three flow modules: customer profile lookup, follow-up cases, and a private Lambda
- Guardrails, a second knowledge base, analytics tags, contact rules and automatic chat tests

**Provided by the workshop**
- Starter versions of the flows and the prompt, the policies and claims backend, and sample data

Workshop: [Build, Test, Optimize: Hands-On with Amazon Connect Customer agentic CX designer](https://catalog.us-east-1.prod.workshops.aws/workshops/dd046ddd-9305-417e-b620-ac4ffc378690/en-US).
I used an AI coding assistant, which wrote the verification Lambda, its tests, the web page and the evaluation scenarios.

## Where things are

| Path | What |
|---|---|
| `files/otp/` | The verification backend (CloudFormation) and its tests |
| `web/` | The website |
| `files/insurance-part1/`, `files/scenario-backend.yaml` | The workshop's starter files, before my changes |

My changes to the two flows were made in the Connect console, so the flow files here don't show them.

## Limits

- **Chat only.** Voice hasn't been tested.
- **Email only reaches verified addresses,** because SES is in sandbox mode.
- **Not ready for production.** It would also need signed chat requests from the website, and redaction in chat transcripts.
