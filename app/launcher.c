/* Jarvis.app's main program. It runs the project's Python inside this process, so macOS sees
 * "Jarvis" (this app's bundle, Info.plist and signature) as the program asking for the microphone,
 * Calendar and Contacts, instead of python3.14 or Terminal.
 *
 *   Jarvis              runs Jarvis (python -m jarvis)
 *   Jarvis --text ...   any other arguments are passed through to Jarvis
 *
 * JARVIS_PROJECT and JARVIS_PYTHON are filled in by scripts/build_app.py. The Python code itself
 * stays in the project folder, so changing Jarvis never needs this file rebuilt.
 */
#include <Python.h>
#include <stdio.h>
#include <unistd.h>

#ifndef JARVIS_PROJECT
#error "build with -DJARVIS_PROJECT=... (scripts/build_app.py does this)"
#endif

static int fail(PyConfig *config, PyStatus status) {
    PyConfig_Clear(config);
    if (PyStatus_IsExit(status)) return status.exitcode;
    Py_ExitStatusException(status);  /* prints the cause and exits */
    return 1;
}

int main(int argc, char **argv) {
    if (chdir(JARVIS_PROJECT) != 0) {
        perror("Jarvis: cannot open the project folder " JARVIS_PROJECT);
        return 1;
    }
    PyConfig config;
    PyConfig_InitPythonConfig(&config);
    config.parse_argv = 0;  /* our arguments are Jarvis's, not the interpreter's */
    PyStatus status;
    /* Starting from the project's venv interpreter path makes Python read .venv/pyvenv.cfg and
     * use the project's installed packages, exactly as `.venv/bin/python -m jarvis` would. */
    status = PyConfig_SetBytesString(&config, &config.program_name, JARVIS_PYTHON);
    if (PyStatus_Exception(status)) return fail(&config, status);
    status = PyConfig_SetBytesString(&config, &config.executable, JARVIS_PYTHON);
    if (PyStatus_Exception(status)) return fail(&config, status);
    /* `python -m` would put the current folder on the path; an embedded interpreter doesn't. */
    status = PyConfig_SetBytesString(&config, &config.pythonpath_env, JARVIS_PROJECT);
    if (PyStatus_Exception(status)) return fail(&config, status);
    status = PyConfig_SetBytesString(&config, &config.run_module, "jarvis");
    if (PyStatus_Exception(status)) return fail(&config, status);
    status = PyConfig_SetBytesArgv(&config, argc, argv);
    if (PyStatus_Exception(status)) return fail(&config, status);
    status = Py_InitializeFromConfig(&config);
    if (PyStatus_Exception(status)) return fail(&config, status);
    PyConfig_Clear(&config);
    return Py_RunMain();
}
