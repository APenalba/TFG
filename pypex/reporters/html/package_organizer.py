"""Organizador de estructura jerárquica de packages para el reporte HTML."""

from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from pypex.core.results import FileAnalysisResult


@dataclass
class PackageNode:
    """Representa un nodo en la estructura jerárquica de packages."""

    name: str
    full_path: str
    files: list[tuple[str, FileAnalysisResult]]
    children: dict[str, "PackageNode"]
    is_root: bool = False
    node_type: str = "directory"  # "directory", "file", "root"

    def __post_init__(self):
        if self.children is None:
            self.children = {}


class PackageOrganizer:
    """Organiza los módulos en una estructura jerárquica de packages."""

    def __init__(self, project_root: str | Path | None = None):
        """
        Inicializa el organizador de packages.

        Args:
            project_root: Ruta raíz del proyecto a analizar
        """
        self.project_root = project_root
        # Extraer el nombre base del directorio analizado
        if project_root:
            self.base_dir = Path(project_root).name
            # Convertir project_root a Path y resolver cualquier símbolo relativo
            self.project_path = Path(project_root).resolve()
        else:
            self.base_dir = "."
            self.project_path = Path(".").resolve()

    def matches_root(self, project_root: str | Path | None) -> bool:
        """Indica si este organizador trabaja con la raíz ``project_root``."""
        other = Path(project_root).resolve() if project_root else Path(".").resolve()
        return other == self.project_path

    def display_path(self, file_path: str) -> str:
        """Ruta que identifica un archivo en el reporte.

        La relativa a la raíz si está dentro del proyecto; si no, la ruta completa con
        ``/`` (dos archivos externos con el mismo nombre no se confunden).
        """
        return self._get_relative_path(file_path) or Path(file_path).as_posix()

    def organize_files_hierarchically(self, files: dict[str, FileAnalysisResult]) -> PackageNode:
        """
        Organiza los archivos en una estructura jerárquica de packages.

        Args:
            files: Diccionario de archivos analizados

        Returns:
            Nodo raíz de la estructura jerárquica
        """
        root = PackageNode(
            name=self.base_dir,
            full_path="",
            files=[],
            children={},
            is_root=True,
            node_type="root",
        )

        for file_path, file_result in files.items():
            rel_path = self._get_relative_path(file_path)
            if rel_path:  # Solo procesar si tenemos una ruta relativa válida
                self._insert_file_in_hierarchy(root, rel_path, file_result)

        return root

    def relative_path(self, file_path: str) -> str | None:
        """Ruta relativa a la raíz del proyecto con ``/``, o None si queda fuera."""
        return self._get_relative_path(file_path)

    def _get_relative_path(self, file_path: str) -> str | None:
        """
        Convierte una ruta absoluta a relativa del proyecto, ignorando la estructura superior.

        Args:
            file_path: Ruta del archivo a convertir

        Returns:
            Ruta relativa desde el directorio de análisis, o None si está fuera del proyecto
        """
        try:
            path_obj = Path(file_path).resolve()

            # Intentar hacer la ruta relativa al directorio del proyecto
            try:
                relative_path = path_obj.relative_to(self.project_path)
                return str(relative_path).replace("\\", "/")
            except ValueError:
                # Si el archivo está fuera del directorio del proyecto, ignorarlo
                return None

        except Exception:
            # En caso de cualquier error, retornar None para ignorar el archivo
            return None

    def _insert_file_in_hierarchy(
        self, root: PackageNode, rel_path: str, file_result: FileAnalysisResult
    ) -> None:
        """
        Inserta un archivo en la estructura jerárquica.

        Args:
            root: Nodo raíz donde insertar
            rel_path: Ruta relativa del archivo
            file_result: Resultado del análisis del archivo
        """
        if not rel_path:
            return

        path_obj = Path(rel_path)
        path_parts = path_obj.parts

        if len(path_parts) == 1:
            # Archivo en la raíz
            root.files.append((rel_path, file_result))
            return

        # Navegar/crear la estructura de directorios
        current_node = root
        for i, part in enumerate(path_parts[:-1]):  # Excluir el nombre del archivo
            if part not in current_node.children:
                # Crear nuevo nodo para este directorio
                current_node.children[part] = PackageNode(
                    name=part,
                    full_path="/".join(path_parts[: i + 1]),
                    files=[],
                    children={},
                    node_type="directory",
                )
            current_node = current_node.children[part]

        # Añadir el archivo al nodo final
        current_node.files.append((rel_path, file_result))

    def generate_flat_package_dict(
        self, files: dict[str, FileAnalysisResult]
    ) -> dict[str, list[tuple[str, FileAnalysisResult]]]:
        """
        Genera la estructura de packages plana (para compatibilidad).

        Args:
            files: Diccionario de archivos analizados

        Returns:
            Diccionario de packages con sus archivos
        """
        packages = defaultdict(list)

        for file_path, file_result in files.items():
            rel_path = self._get_relative_path(file_path)
            if not rel_path:
                continue

            # Obtener el directorio del archivo
            path_obj = Path(rel_path)
            if len(path_obj.parts) > 1:
                package_path = str(path_obj.parent).replace("\\", "/")
            else:
                package_path = "."  # Raíz del proyecto

            packages[package_path].append((rel_path, file_result))

        return dict(packages)

    def get_package_statistics(self, root: PackageNode) -> dict[str, Any]:
        """
        Obtiene estadísticas de la estructura de packages.

        Args:
            root: Nodo raíz de la estructura

        Returns:
            Diccionario con estadísticas
        """
        packages_by_depth: defaultdict[int, int] = defaultdict(int)
        stats: dict[str, Any] = {"total_packages": 0, "total_files": 0, "max_depth": 0}

        def _count_recursive(node: PackageNode, depth: int) -> None:
            if not node.is_root:
                stats["total_packages"] += 1
                packages_by_depth[depth] += 1

            stats["total_files"] += len(node.files)
            stats["max_depth"] = max(stats["max_depth"], depth)

            for child in node.children.values():
                _count_recursive(child, depth + 1)

        _count_recursive(root, 0)
        # Un dict normal: un defaultdict crearía claves al consultar profundidades ausentes
        stats["packages_by_depth"] = dict(packages_by_depth)
        return stats
