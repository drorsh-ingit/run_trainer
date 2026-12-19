/** The models the app offers. Keep in step with backend/services/ai_models.py. */
export const DEFAULT_MODEL = "claude-sonnet-5-5";

export const AI_MODELS = [
  { value: "claude-opus-5-5",           label: "Claude Opus 5.5",   badge: "Most capable", provider: "Anthropic" },
  { value: DEFAULT_MODEL,               label: "Claude Sonnet 5.5", badge: "Balanced",     provider: "Anthropic" },
  { value: "claude-haiku-4-5-20251001", label: "Claude Haiku 4.5",  badge: "Fast & cheap", provider: "Anthropic" },
  { value: "gpt-4o",                    label: "GPT-4o",            badge: "Most capable", provider: "OpenAI"    },
  { value: "gpt-4o-mini",               label: "GPT-4o mini",       badge: "Balanced",     provider: "OpenAI"    },
  { value: "gpt-3.5-turbo",             label: "GPT-3.5 Turbo",     badge: "Fast & cheap", provider: "OpenAI"    },
];
