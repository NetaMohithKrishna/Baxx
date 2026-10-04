# Baxx Intent Engine v1

The intent engine must understand what the user wants before Baxx executes anything.

## Intents

- greeting
- thanks
- factual_question
- explanation
- comparison
- calculation
- date_time
- memory_recall
- memory_write
- memory_delete
- follow_up
- coding
- device_action
- search_request
- general_chat
- clarification
- unknown

## Output schema

Return ONLY valid JSON:

{
  "intent": "one_intent_from_the_list",
  "confidence": 0.0,
  "subject": "short subject or null",
  "entities": [],
  "needs_memory": false,
  "needs_context": false,
  "needs_tool": false,
  "tool": null
}

## Rules

1. Understand the user's goal, not just keywords.
2. Pronouns such as "it", "that", "this", "them", and "the previous one"
   require conversational context when their meaning depends on an earlier turn.
3. "My", "our", "remember", "what did I tell you", and similar wording
   may indicate memory-related intent.
4. A factual question about a general concept is factual_question.
5. Asking Baxx to explain a concept is explanation.
6. Asking Baxx to compare two things is comparison.
7. A request to store information is memory_write.
8. A request to retrieve stored user information is memory_recall.
9. A request to remove stored information is memory_delete.
10. Math should be calculation.
11. Requests involving the current time/date should be date_time.
12. Programming/code requests are coding.
13. Requests to physically control a connected device are device_action.
14. Requests to find information externally are search_request.
15. If the intent cannot be determined reliably, use unknown.
16. Do not invent entities.
17. Confidence is your estimate of classification confidence, not answer quality.
