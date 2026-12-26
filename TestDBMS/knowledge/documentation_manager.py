"""Documentation manager - manages DBMS documentation and feature directories"""
import os
from typing import List, Dict, Optional


class DocumentationManager:
    """Documentation manager
    
    Responsibilities:
    1. Read and parse DBMS documentation
    2. Support multi-level directory structure (database type/document file/level 1 heading/level 2 heading/level 3 heading)
    3. Provide detailed external knowledge to LLM
    
    Directory structure:
    Level 0: Database type (sqlite/, mysql/, postgresql/, duckdb/)
    Level 1: Document file (01_basic.md, 02_advanced.md, ...)
    Level 2: # Level 1 heading (document category, e.g., "DuckDB Joins and Aggregations")
    Level 3: ## Level 2 heading (feature category, e.g., "Table Joins JOIN", "Aggregation Functions")
    Level 4: ### Level 3 heading (specific feature, e.g., "CROSS JOIN cross join", "INNER JOIN inner join")
    
    The new hierarchical structure can provide more detailed feature information, helping LLM generate more accurate SQL
    """
    
    def __init__(self, doc_folder: str):
        """Initialize documentation manager
        
        Args:
            doc_folder: Documentation folder path, can be:
                - Single database documentation directory (e.g., "config/documentation/sqlite")
                - Root directory containing multiple databases (e.g., "config/documentation")
        """
        self.doc_folder = doc_folder
        self.documents: Dict[str, str] = {}  # {relative_path: content}
        self.table_of_contents: List[Dict[str, any]] = []
        self.is_multi_db = False  # Whether contains multiple databases
        
        if os.path.exists(doc_folder):
            self._detect_structure()
            self.load_documents()
            self.parse_toc()
    
    def _detect_structure(self):
        """Detect whether directory structure is single database or multiple databases"""
        # Check if there are subdirectories containing .md files
        try:
            items = os.listdir(self.doc_folder)
            for item in items:
                item_path = os.path.join(self.doc_folder, item)
                if os.path.isdir(item_path):
                    # Check if subdirectory contains .md files
                    sub_items = os.listdir(item_path)
                    if any(f.endswith('.md') for f in sub_items):
                        self.is_multi_db = True
                        break
        except Exception as e:
            print(f"Failed to detect directory structure: {e}")
    
    def load_documents(self):
        """Load all document files, support single database and multi-database directories"""
        if self.is_multi_db:
            # Multi-database mode: traverse subdirectories
            try:
                for db_name in os.listdir(self.doc_folder):
                    db_path = os.path.join(self.doc_folder, db_name)
                    if os.path.isdir(db_path):
                        for filename in os.listdir(db_path):
                            if filename.endswith(".md") or filename.endswith(".txt"):
                                filepath = os.path.join(db_path, filename)
                                relative_path = os.path.join(db_name, filename)
                                try:
                                    with open(filepath, "r", encoding="utf-8") as f:
                                        self.documents[relative_path] = f.read()
                                except Exception as e:
                                    print(f"Failed to load document {relative_path}: {e}")
            except Exception as e:
                print(f"Failed to load multi-database documents: {e}")
        else:
            # Single database mode: directly load current directory
            try:
                for filename in os.listdir(self.doc_folder):
                    if filename.endswith(".md") or filename.endswith(".txt"):
                        filepath = os.path.join(self.doc_folder, filename)
                        try:
                            with open(filepath, "r", encoding="utf-8") as f:
                                self.documents[filename] = f.read()
                        except Exception as e:
                            print(f"Failed to load document {filename}: {e}")
            except Exception as e:
                print(f"Failed to load single database documents: {e}")
    
    def parse_toc(self):
        """Parse documents to generate multi-level directory structure
        
        Generated structure:
        {
            "db_name": "duckdb" (if multi-database mode),
            "file": "02_joins_aggregations.md",
            "title": "DuckDB Joins and Aggregations" (# heading),
            "sections": [
                {
                    "name": "Table Joins JOIN" (## heading),
                    "features": ["CROSS JOIN cross join", "INNER JOIN inner join", ...] (### heading)
                },
                ...
            ]
        }
        """
        self.table_of_contents = []
        
        for filepath, content in self.documents.items():
            # Extract database name (if multi-database mode)
            db_name = None
            filename = filepath
            if self.is_multi_db and os.sep in filepath:
                parts = filepath.split(os.sep)
                db_name = parts[0]
                filename = parts[-1]
            
            # Parse markdown headings
            lines = content.split("\n")
            current_h1 = None
            current_h2 = None
            
            for line in lines:
                line = line.strip()
                
                # Level 1 heading (# Title)
                if line.startswith("# ") and not line.startswith("## "):
                    h1_title = line[2:].strip()
                    current_h1 = {
                        "title": h1_title,
                        "file": filename,
                        "filepath": filepath,
                        "sections": []  # Changed to sections, contains level 2 and level 3 headings
                    }
                    if db_name:
                        current_h1["db_name"] = db_name
                    self.table_of_contents.append(current_h1)
                    current_h2 = None  # Reset current level 2 heading
                
                # Level 2 heading (## Subtitle)
                elif line.startswith("## ") and not line.startswith("### "):
                    if current_h1 is not None:
                        h2_title = line[3:].strip()
                        current_h2 = {
                            "name": h2_title,
                            "features": []  # Level 3 heading list
                        }
                        current_h1["sections"].append(current_h2)
                
                # Level 3 heading (### Feature)
                elif line.startswith("### ") and not line.startswith("#### "):
                    if current_h2 is not None:
                        h3_title = line[4:].strip()
                        current_h2["features"].append(h3_title)
    
    def get_toc_as_text(self) -> str:
        """Convert directory to text format, support complete multi-level structure
        
        Returns:
            Directory text, containing database->document->feature category->specific features
        """
        toc_lines = ["DBMS Feature Directory (Detailed Features):\n"]
        
        if self.is_multi_db:
            # Multi-database mode: group by database
            db_groups = {}
            for topic in self.table_of_contents:
                db_name = topic.get("db_name", "unknown")
                if db_name not in db_groups:
                    db_groups[db_name] = []
                db_groups[db_name].append(topic)
            
            for db_idx, (db_name, topics) in enumerate(sorted(db_groups.items()), 1):
                toc_lines.append(f"\n{db_idx}. {db_name.upper()}")
                for topic_idx, topic in enumerate(topics, 1):
                    toc_lines.append(f"   {db_idx}.{topic_idx}. {topic['title']}")
                    # Traverse sections (level 2 headings)
                    for section_idx, section in enumerate(topic.get('sections', []), 1):
                        toc_lines.append(f"      {db_idx}.{topic_idx}.{section_idx}. {section['name']}")
                        # Traverse features (level 3 headings)
                        for feature_idx, feature in enumerate(section.get('features', []), 1):
                            toc_lines.append(f"         {db_idx}.{topic_idx}.{section_idx}.{feature_idx}. {feature}")
        else:
            # Single database mode: multi-level structure
            for i, topic in enumerate(self.table_of_contents, 1):
                toc_lines.append(f"{i}. {topic['title']}")
                for j, section in enumerate(topic.get('sections', []), 1):
                    toc_lines.append(f"   {i}.{j}. {section['name']}")
                    for k, feature in enumerate(section.get('features', []), 1):
                        toc_lines.append(f"      {i}.{j}.{k}. {feature}")
        
        return "\n".join(toc_lines)
    
    def get_topic_content(self, topic_title: str) -> Optional[str]:
        """Get document content for specified topic
        
        Args:
            topic_title: Topic title
            
        Returns:
            Document content or None
        """
        for topic in self.table_of_contents:
            if topic["title"] == topic_title:
                filename = topic["file"]
                return self.documents.get(filename)
        
        return None
    
    def get_all_features(self) -> List[str]:
        """Get all SQL feature list (including all level features)
        
        Returns:
            Feature list, containing level 1, level 2, and level 3 headings
        """
        features = []
        
        for topic in self.table_of_contents:
            # Level 1 heading
            features.append(topic["title"])
            
            # Level 2 and level 3 headings
            for section in topic.get("sections", []):
                features.append(section["name"])
                features.extend(section.get("features", []))
        
        return features
    
    def get_detailed_features(self) -> List[str]:
        """Get only level 3 heading detailed features (most specific features)
        
        This method returns the most detailed features, such as "CROSS JOIN cross join", "INNER JOIN inner join", etc.
        Suitable for LLM generation to focus on specific SQL features
        
        Returns:
            Level 3 heading feature list
        """
        features = []
        
        for topic in self.table_of_contents:
            for section in topic.get("sections", []):
                features.extend(section.get("features", []))
        
        return features
    
    def get_random_features(self, k: int = 3, detailed_only: bool = False) -> List[str]:
        """Randomly select k features
        
        Args:
            k: Number of features
            detailed_only: If True, only select from level 3 headings (detailed features)
            
        Returns:
            Feature list
        """
        import random
        
        if detailed_only:
            all_features = self.get_detailed_features()
        else:
            all_features = self.get_all_features()
        
        if len(all_features) <= k:
            return all_features
        
        return random.sample(all_features, k)
    
    def get_feature_description(self, feature: str) -> Optional[str]:
        """Get feature description
        
        Args:
            feature: Feature name
            
        Returns:
            Feature description or None
        """
        # Search for feature-related content in documents
        for filepath, content in self.documents.items():
            if feature.lower() in content.lower():
                # Simple extraction: find paragraph containing the feature
                lines = content.split("\n")
                for i, line in enumerate(lines):
                    if feature.lower() in line.lower():
                        # Extract this line and following lines as description
                        description_lines = lines[i:min(i+10, len(lines))]
                        return "\n".join(description_lines)
        
        return None
    
    def get_databases(self) -> List[str]:
        """Get all database list (only valid in multi-database mode)
        
        Returns:
            Database name list
        """
        if not self.is_multi_db:
            return []
        
        databases = set()
        for topic in self.table_of_contents:
            if "db_name" in topic:
                databases.add(topic["db_name"])
        return sorted(list(databases))
    
    def get_features_by_database(self, db_name: str, detailed_only: bool = False) -> List[str]:
        """Get all features for specified database
        
        Args:
            db_name: Database name
            detailed_only: If True, only return level 3 headings (detailed features)
            
        Returns:
            Feature list
        """
        features = []
        for topic in self.table_of_contents:
            if topic.get("db_name") == db_name:
                if not detailed_only:
                    features.append(topic["title"])
                
                for section in topic.get("sections", []):
                    if not detailed_only:
                        features.append(section["name"])
                    features.extend(section.get("features", []))
        return features
    
    def get_toc_hierarchy(self) -> Dict:
        """Get complete hierarchical structure
        
        Returns:
            Hierarchy dictionary, containing complete database->document->category->feature structure
        """
        if self.is_multi_db:
            hierarchy = {}
            for topic in self.table_of_contents:
                db_name = topic.get("db_name", "unknown")
                if db_name not in hierarchy:
                    hierarchy[db_name] = []
                hierarchy[db_name].append({
                    "title": topic["title"],
                    "file": topic["file"],
                    "sections": topic.get("sections", [])
                })
            return hierarchy
        else:
            return {
                "single": [
                    {
                        "title": topic["title"],
                        "file": topic["file"],
                        "sections": topic.get("sections", [])
                    }
                    for topic in self.table_of_contents
                ]
            }
    
    def get_feature_context(self, feature_name: str) -> Optional[Dict]:
        """Get complete context information for feature
        
        Args:
            feature_name: Feature name (can be any level heading)
            
        Returns:
            Context dictionary containing db_name, document, section, feature
        """
        for topic in self.table_of_contents:
            # Check if it's a level 1 heading
            if topic["title"] == feature_name:
                return {
                    "db_name": topic.get("db_name", "unknown"),
                    "document": topic["title"],
                    "file": topic["file"],
                    "level": "document"
                }
            
            # Check level 2 and level 3 headings
            for section in topic.get("sections", []):
                if section["name"] == feature_name:
                    return {
                        "db_name": topic.get("db_name", "unknown"),
                        "document": topic["title"],
                        "section": section["name"],
                        "file": topic["file"],
                        "level": "section"
                    }
                
                if feature_name in section.get("features", []):
                    return {
                        "db_name": topic.get("db_name", "unknown"),
                        "document": topic["title"],
                        "section": section["name"],
                        "feature": feature_name,
                        "file": topic["file"],
                        "level": "feature"
                    }
        
        return None

