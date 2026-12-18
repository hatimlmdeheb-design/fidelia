"""Permission catalogue and system roles. Custom roles per tenant are stored in the DB."""

PERMISSIONS: dict[str, str] = {
    "business.manage": "Editar datos e identidad visual del negocio",
    "program.manage": "Configurar el programa de fidelización y recompensas",
    "customers.view": "Ver la lista y ficha de clientes",
    "customers.manage": "Crear, editar y bloquear clientes",
    "customers.export": "Exportar datos de clientes",
    "customers.privacy": "Gestionar solicitudes RGPD (exportar, rectificar, suprimir)",
    "cards.scan": "Escanear tarjetas e identificar clientes",
    "stamps.add": "Añadir sellos y registrar visitas",
    "points.add": "Registrar puntos",
    "rewards.redeem": "Validar canjes de recompensas",
    "transactions.view_own": "Ver las operaciones propias",
    "transactions.view_all": "Ver todas las operaciones del negocio",
    "transactions.correct": "Corregir operaciones (retirar sellos o puntos)",
    "employees.manage": "Gestionar empleados y roles",
    "campaigns.manage": "Crear y enviar campañas",
    "automations.manage": "Configurar automatizaciones",
    "stats.view": "Ver estadísticas",
    "qr.download": "Descargar el QR de captación",
    "billing.manage": "Gestionar plan y facturación",
    "audit.view": "Ver el registro de actividad",
    "support.use": "Abrir y consultar solicitudes de soporte",
}

ALL = set(PERMISSIONS)

SYSTEM_ROLES: dict[str, dict] = {
    "owner": {"name": "Propietario", "permissions": ALL},
    "manager": {"name": "Encargado", "permissions": ALL - {"billing.manage", "employees.manage", "customers.privacy"}},
    "staff": {
        "name": "Empleado",
        "permissions": {"cards.scan", "stamps.add", "points.add", "rewards.redeem", "transactions.view_own", "support.use"},
    },
}
