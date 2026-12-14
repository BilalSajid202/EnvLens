// Integration with the Microsoft Python and Jupyter extensions (FR-VSC-004, A-01, A-02).
// Both are optional: every call is feature-detected and failures fall back gracefully.
import * as vscode from "vscode";

interface EnvironmentPath {
  path: string;
}
interface PythonEnvironmentsApi {
  getActiveEnvironmentPath(resource?: vscode.Uri): EnvironmentPath;
  onDidChangeActiveEnvironmentPath: vscode.Event<unknown>;
}
interface PythonApi {
  environments?: PythonEnvironmentsApi;
}

export class PythonIntegration implements vscode.Disposable {
  private api: PythonApi | undefined;
  private readonly emitter = new vscode.EventEmitter<void>();
  readonly onDidChangeInterpreter = this.emitter.event;
  private disposables: vscode.Disposable[] = [];

  get available(): boolean {
    return !!this.api?.environments;
  }

  get jupyterAvailable(): boolean {
    return !!vscode.extensions.getExtension("ms-toolsai.jupyter");
  }

  async activate(): Promise<void> {
    const ext = vscode.extensions.getExtension<PythonApi>("ms-python.python");
    if (!ext) return;
    try {
      this.api = ext.isActive ? ext.exports : await ext.activate();
      const env = this.api?.environments;
      if (env?.onDidChangeActiveEnvironmentPath) {
        this.disposables.push(env.onDidChangeActiveEnvironmentPath(() => this.emitter.fire()));
      }
    } catch {
      this.api = undefined;
    }
  }

  /** RC-RUN: the selected interpreter for a resource, else python.defaultInterpreterPath. */
  selectedInterpreter(resource?: vscode.Uri): string | undefined {
    try {
      const p = this.api?.environments?.getActiveEnvironmentPath(resource)?.path;
      if (p) return p;
    } catch {
      /* fall through */
    }
    const configured = vscode.workspace.getConfiguration("python", resource).get<string>("defaultInterpreterPath");
    return configured && configured !== "python" ? configured : undefined;
  }

  /** RC-NB: the kernel's interpreter if the Jupyter extension exposes it; otherwise undefined
   * and the engine infers the kernel from notebook metadata ("kernel inferred"). */
  async notebookInterpreter(notebook: vscode.NotebookDocument): Promise<{ python?: string; remote?: string }> {
    const ext = vscode.extensions.getExtension("ms-toolsai.jupyter");
    if (!ext) return {};
    try {
      // eslint-disable-next-line @typescript-eslint/no-explicit-any
      const api: any = ext.isActive ? ext.exports : await ext.activate();
      const kernel = await api?.kernels?.getKernel?.(notebook.uri);
      // eslint-disable-next-line @typescript-eslint/no-explicit-any
      const conn: any = kernel?.connection ?? kernel?.kernelConnectionMetadata ?? kernel;
      const python: string | undefined =
        conn?.interpreter?.uri?.fsPath ?? conn?.interpreter?.path ?? conn?.kernelSpec?.interpreterPath;
      const remote: string | undefined = conn?.baseUrl ?? conn?.serverProviderHandle?.id;
      return { python, remote: python ? undefined : remote };
    } catch {
      return {};
    }
  }

  async selectInterpreter(python: string): Promise<void> {
    // The Python extension accepts a path for this command in recent versions; fall back to the picker.
    try {
      await vscode.commands.executeCommand("python.setInterpreter", python);
    } catch {
      await vscode.commands.executeCommand("python.setInterpreter");
    }
  }

  async selectKernel(): Promise<void> {
    try {
      await vscode.commands.executeCommand("notebook.selectKernel");
    } catch {
      /* no notebook editor */
    }
  }

  async restartKernel(): Promise<void> {
    try {
      await vscode.commands.executeCommand("jupyter.restartkernel");
    } catch {
      /* not available */
    }
  }

  dispose(): void {
    this.emitter.dispose();
    this.disposables.forEach((d) => d.dispose());
  }
}
