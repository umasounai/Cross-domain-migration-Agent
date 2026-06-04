/**
 * JsonUtils
 * Common utility functions for cleaning and parsing JSON payloads returned by LLMs.
 */
export const JsonUtils = {
    cleanAndParseJSON: (rawText) => {
        let clean = rawText.trim();
        if (clean.includes('```json')) {
            clean = clean.split('```json')[1].split('```')[0].trim();
        } else if (clean.includes('```')) {
            clean = clean.split('```')[1].split('```')[0].trim();
        }
        return JSON.parse(clean);
    }
};
