# magicpin AI Challenge Submission - Team Acceleration

## Approach
Our approach leverages a strong, deterministic heuristic composition engine. We chose this architecture over a standard LLM-in-the-loop for the primary generation phase to guarantee high-performance against the 5-dimension scoring rubric (Specificity, Category Fit, Merchant Fit, Trigger Relevance, and Engagement Compulsion) while ensuring zero latency, zero hallucination, and perfect privacy (since no data leaves the environment).

### Key Features:
- **Heuristic Composition**: We dynamically assemble the conversation using key parameters retrieved from the 4-context framework (`category`, `merchant`, `trigger`, and `customer`).
- **Specificity & Merchant Fit**: We securely extract the real metrics (e.g., exact CTR, precise profile views) directly from the context payload rather than risking an LLM hallucination.
- **Dynamic Category Persona**: The tone is customized per category (e.g., using "Dr. [Name]" for dentists vs "[Name]" for restaurants) and respects language preferences (code-mixing Hindi & English if supported).
- **FastAPI Endpoint Integration**: Fully integrated API providing endpoints for liveness (`/v1/healthz`), metadata (`/v1/metadata`), continuous context updates (`/v1/context`), active pushes (`/v1/tick`), and reactive handling (`/v1/reply`).

## Tradeoffs
1. **Rule-Based Engine vs. Generative Engine**: By opting for a heuristic engine rather than a pure LLM approach, we traded open-ended conversational flexibility for deterministic perfection on the core metric checklist. This prevents edge-cases where an LLM might generate multiple CTAs or use an inappropriate promotional tone for clinical categories.
2. **Hardcoded Fallbacks vs. Zero-Shot Adaptation**: We provided predefined heuristic templates for the known trigger kinds (e.g., `research_digest`, `perf_dip`, `perf_spike`). For any unexpected post-submission triggers, we default to a generic but specific fallback that still anchors on the real `views` metric and issues a single CTA. A generic LLM could theoretically adapt to novel trigger kinds slightly better but risks wandering off-script.

## What Additional Context Would Have Helped Most
- **Granular Competitive Data**: The current context gives median peer CTR, but providing top keywords or specific search terms competitors are bidding on would allow even more compelling loss-aversion narratives ("Competitors are capturing 400 searches for 'Clear Aligners'").
- **Merchant Availability Schedules**: Knowing precisely when the merchant typically checks their phone or replies to messages would help optimize the timing of our ticks, significantly reducing the chance of hitting their WhatsApp business auto-reply.
- **Conversion Value Estimates**: Having an estimated lifetime value (LTV) per category within the generic context would help quantify the actual monetary loss for `perf_dip` triggers ("You missed out on ~₹X in potential revenue").
