"""Parser principal para análisis de código Python usando AST estándar y Astroid.

Este módulo implementa la funcionalidad de parsing de archivos Python utilizando
tanto el módulo AST estándar como Astroid para análisis avanzado.

Classes:
    ASTParser: Parser principal con soporte para AST y Astroid
"""

import ast
import tokenize
from pathlib import Path

import astroid

from pypex.core.interfaces import IASTParser, ParsingError
from pypex.services.logging_service import get_logger

logger = get_logger(__name__)


def resolve_module_name(file_path: Path, project_root: Path | None = None) -> str:
    """Resolve a filesystem path to a stable dotted Python module name."""
    path = Path(file_path).resolve()
    package_parts: list[str] = []
    current = path.parent
    while (current / "__init__.py").exists():
        package_parts.append(current.name)
        current = current.parent

    if package_parts:
        package_parts.reverse()
        if path.stem != "__init__":
            package_parts.append(path.stem)
        return ".".join(package_parts)

    if project_root is not None:
        root = Path(project_root).resolve()
        try:
            relative = path.relative_to(root)
        except ValueError:
            pass
        else:
            parts = list(relative.with_suffix("").parts)
            if parts and parts[-1] == "__init__":
                parts.pop()
            return ".".join(parts)

    return path.stem


class ASTParser(IASTParser):
    """Parser robusto para análisis de código Python usando AST estándar y Astroid.

    Esta clase implementa la interfaz IASTParser y proporciona métodos para parsear
    archivos Python utilizando tanto el módulo AST estándar como Astroid.

    Methods:
        parse_file: Parsea usando AST estándar de Python
        parse_with_astroid: Parsea usando Astroid para análisis avanzado
        extract_functions: Extrae definiciones de funciones del AST
        extract_classes: Extrae definiciones de clases del AST
        extract_imports: Extrae declaraciones de importación del AST
    """

    def __init__(self):
        """Inicializa el parser AST."""
        logger.debug("ASTParser inicializado")

    def parse_file(self, file_path: str | Path, source: str | None = None) -> ast.Module:
        """Parsea un archivo Python y devuelve su AST.

        Args:
            file_path: Ruta al archivo a parsear.
            source: Código fuente ya leído (``read_source``); si se omite se lee de disco.

        Returns:
            ast.Module: El AST del archivo.

        Raises:
            FileNotFoundError: Si el archivo no existe.
            ParsingError: Si el archivo no se puede leer/decodificar (se respeta la
                declaración de codificación PEP 263) o contiene errores de sintaxis.
        """
        path = Path(file_path)
        logger.debug(f"Parseando archivo con AST estándar: {path}")

        source = self._load_source(file_path, source)
        try:
            ast_tree = ast.parse(source, filename=str(path))
        except (SyntaxError, ValueError) as e:
            logger.error(f"Error de sintaxis parseando {file_path}: {str(e)}")
            raise ParsingError(f"Error al parsear {file_path}: {str(e)}") from e
        logger.debug(f"AST generado correctamente para {path}")
        return ast_tree

    def _load_source(self, file_path: str | Path, source: str | None) -> str:
        """Comprueba que el archivo existe y devuelve ``source`` o, si falta, su contenido."""
        path = Path(file_path)
        if not path.is_file():
            logger.error(f"El archivo {file_path} no existe o no es un archivo")
            raise FileNotFoundError(f"El archivo {file_path} no existe")
        return self.read_source(path) if source is None else source

    def read_source(self, file_path: str | Path) -> str:
        """Lee el código fuente respetando la codificación PEP 263 (``tokenize.open``).

        Raises:
            ParsingError: Si la codificación declarada es inválida o no se puede decodificar.
        """
        path = Path(file_path)
        try:
            with tokenize.open(path) as file:
                source = file.read()
        except (SyntaxError, UnicodeError, LookupError, OSError) as e:
            logger.error(f"No se pudo leer {path}: {str(e)}")
            raise ParsingError(f"Error al leer {path}: {str(e)}") from e
        logger.debug(f"Archivo leído correctamente: {len(source)} caracteres")
        return source

    def parse_with_astroid(
        self,
        file_path: str | Path,
        source: str | None = None,
        project_root: str | Path | None = None,
    ) -> astroid.nodes.Module:
        """Parsea un archivo Python usando astroid para análisis más avanzados.

        Args:
            file_path: Ruta al archivo a parsear.
            source: Código fuente ya leído (``read_source``); si se omite se lee de disco.
            project_root: Raíz del proyecto analizado. Da nombre a los módulos fuera de
                un paquete clásico (p. ej. paquetes de espacio de nombres PEP 420) con su
                ruta relativa, para que los imports entre módulos del proyecto se resuelvan.

        Returns:
            astroid.nodes.Module: El árbol de sintaxis abstracta del archivo.

        Raises:
            FileNotFoundError: Si el archivo no existe.
            ParsingError: Si hay errores de lectura, codificación o parseo.
        """
        path = Path(file_path)
        logger.debug(f"Parseando archivo con Astroid: {path}")

        content = self._load_source(file_path, source)
        logger.debug(f"Archivo leído para Astroid: {len(content)} caracteres")

        try:
            module_name = resolve_module_name(path, Path(project_root) if project_root else None)
            astroid_tree = astroid.parse(content, module_name=module_name, path=str(path))
        except Exception as e:
            logger.error(f"Error parseando {file_path} con Astroid: {str(e)}")
            raise ParsingError(f"Error al parsear {file_path} con astroid: {str(e)}") from e
        logger.debug(f"Árbol Astroid generado correctamente para {path}")
        return astroid_tree

    @staticmethod
    def extract_functions(tree: ast.Module) -> list[ast.FunctionDef | ast.AsyncFunctionDef]:
        """Extrae todas las definiciones de funciones (síncronas y ``async``) del AST.

        Args:
            tree: El AST a analizar.

        Returns:
            Lista de definiciones de funciones (``FunctionDef`` y ``AsyncFunctionDef``).
        """
        functions = [
            node
            for node in ast.walk(tree)
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
        ]
        logger.debug(f"Extraídas {len(functions)} definiciones de funciones")
        return functions

    @staticmethod
    def extract_classes(tree: ast.Module) -> list[ast.ClassDef]:
        """Extrae todas las definiciones de clases del AST.

        Args:
            tree: El AST a analizar.

        Returns:
            List[ast.ClassDef]: Lista de definiciones de clases.
        """
        classes = [node for node in ast.walk(tree) if isinstance(node, ast.ClassDef)]
        logger.debug(f"Extraídas {len(classes)} definiciones de clases")
        return classes

    @staticmethod
    def extract_imports(tree: ast.Module) -> set[str]:
        """Extrae todos los imports del AST.

        Args:
            tree: El AST a analizar.

        Returns:
            Set[str]: Conjunto de nombres de módulos importados.
        """
        imports = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for name in node.names:
                    imports.add(name.name)
            elif isinstance(node, ast.ImportFrom):
                if node.module:
                    imports.add(node.module)

        logger.debug(f"Extraídos {len(imports)} imports únicos")
        return imports
