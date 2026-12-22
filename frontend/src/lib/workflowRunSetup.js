// Run dialog starting values: declared defaults, false for checkboxes, empty text otherwise.
export function initialWorkflowParameters(workflow) {
  const values = {};
  for (const [name, spec] of Object.entries(workflow.inputs ?? {})) {
    if (spec.default !== undefined && spec.default !== null) {
      values[name] = spec.default;
    } else if (spec.type === "boolean") {
      values[name] = false;
    } else {
      values[name] = "";
    }
  }
  return values;
}

const JSON_PARAMETER_TYPES = new Set(["array", "object"]);

// Text shown in a field. List and object values are edited as JSON.
export function runParameterDraftValue(spec, value) {
  if (value === undefined || value === null) return "";
  if (JSON_PARAMETER_TYPES.has(spec?.type) && typeof value !== "string") {
    return JSON.stringify(value);
  }
  return value;
}

function schemaTypeMatches(type, value) {
  if (type === "integer") return Number.isInteger(value);
  if (type === "number") return typeof value === "number" && Number.isFinite(value);
  if (type === "array") return Array.isArray(value);
  if (type === "object") return value !== null && typeof value === "object" && !Array.isArray(value);
  if (type === "null") return value === null;
  return typeof value === type;
}

// A pattern JavaScript can't compile (Python-only syntax such as "(?i)") is left to the
// backend, which checks every input again, instead of breaking the form that asked.
function patternRejects(pattern, value) {
  let expression;
  try {
    expression = new RegExp(pattern, "u");
  } catch {
    return false;
  }
  return !expression.test(value);
}

function schemaValueError(schema, value) {
  if (!schema || typeof schema !== "object") return "";
  const types = Array.isArray(schema.type) ? schema.type : schema.type ? [schema.type] : [];
  if (types.length && !types.some((type) => schemaTypeMatches(type, value))) {
    return `Expected ${types.filter((type) => type !== "null").join(" or ")}`;
  }
  if (Array.isArray(schema.enum) && !schema.enum.some((choice) => Object.is(choice, value))) {
    return "Choose a valid option";
  }
  if (typeof value === "number") {
    if (typeof schema.minimum === "number" && value < schema.minimum) {
      return `Must be at least ${schema.minimum}`;
    }
    if (typeof schema.maximum === "number" && value > schema.maximum) {
      return `Must be at most ${schema.maximum}`;
    }
  }
  if (typeof value === "string") {
    if (typeof schema.minLength === "number" && value.length < schema.minLength) {
      return `Must be at least ${schema.minLength} characters`;
    }
    if (typeof schema.maxLength === "number" && value.length > schema.maxLength) {
      return `Must be at most ${schema.maxLength} characters`;
    }
    if (typeof schema.pattern === "string" && patternRejects(schema.pattern, value)) {
      return "Does not match the required format";
    }
  }
  if (Array.isArray(value)) {
    if (typeof schema.minItems === "number" && value.length < schema.minItems) {
      return `Needs at least ${schema.minItems} items`;
    }
    if (typeof schema.maxItems === "number" && value.length > schema.maxItems) {
      return `Allows at most ${schema.maxItems} items`;
    }
    if (schema.items && typeof schema.items === "object") {
      const index = value.findIndex((item) => schemaValueError(schema.items, item));
      if (index >= 0) return `Item ${index + 1}: ${schemaValueError(schema.items, value[index])}`;
    }
  }
  return "";
}

function parseRunParameter(spec, value) {
  if (typeof value !== "string") return { value };
  const text = value.trim();
  if (spec.type === "integer") {
    return /^[-+]?\d+$/.test(text) ? { value: Number(text) } : { error: "Enter a whole number" };
  }
  if (spec.type === "number") {
    const parsed = Number(text);
    return text && Number.isFinite(parsed) ? { value: parsed } : { error: "Enter a number" };
  }
  if (JSON_PARAMETER_TYPES.has(spec.type)) {
    try {
      return { value: JSON.parse(text) };
    } catch {
      return {
        error: spec.type === "array" ? 'Enter a JSON list, e.g. ["a", "b"]' : "Enter a JSON object",
      };
    }
  }
  return { value };
}

// Convert field drafts to the input types declared by the workflow.
export function coerceWorkflowParameters(workflow, values) {
  const errors = {};
  const parameters = { ...values };
  for (const [name, spec] of Object.entries(workflow.inputs ?? {})) {
    const value = values[name];
    const empty = value === undefined || value === null || value === "";
    if (spec.required && empty) {
      errors[name] = "Required";
      continue;
    }
    if (empty) {
      // Leave typed inputs unset so the workflow default applies.
      if (spec.type !== "string" && spec.type !== "enum") delete parameters[name];
      continue;
    }
    const parsed = parseRunParameter(spec, value);
    if (parsed.error) {
      errors[name] = parsed.error;
      continue;
    }
    parameters[name] = parsed.value;
    if (spec.type === "enum" && Array.isArray(spec.choices) && !spec.choices.includes(parsed.value)) {
      errors[name] = "Choose a valid option";
      continue;
    }
    const schemaError = schemaValueError(spec.schema, parsed.value);
    if (schemaError) errors[name] = schemaError;
  }
  return { errors, parameters };
}
