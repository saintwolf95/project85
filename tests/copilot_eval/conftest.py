def pytest_addoption(parser):
    parser.addoption("--informe-v224-router", help="Ruta del JSON sintético de cobertura y perfil de v2.24")
    parser.addoption("--live", action="store_true", help="Usar el modelo real con datos exclusivamente ficticios")
    parser.addoption("--pausa-live", type=float, default=0.0, help="Segundos mínimos entre inicios de llamadas live (fuera de la latencia medida)")
    parser.addoption("--informe-copilot", help="Ruta del informe Markdown")
    parser.addoption("--informe-planificador", help="Ruta del informe Markdown del planificador")
    parser.addoption("--informe-decisions", help="Ruta del informe Markdown de Decisions")
