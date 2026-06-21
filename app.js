import { ContentWorkflowEngine } from './src/workflow/ContentWorkflowEngine.js';
import { UIController } from './src/ui/UIController.js';

// --- Initialization ---
// The app.js file is now purely an entry point that glues the decoupled modules together.

const engine = new ContentWorkflowEngine();

document.addEventListener('DOMContentLoaded', () => {
    // Inject dependencies into UI controller and bootstrap the application
    UIController.init(engine);
});
