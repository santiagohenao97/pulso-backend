output "api_url" {
  description = "Dirección del backend para la variable API_URL de cada equipo."
  value       = "https://${aws_cloudfront_distribution.api.domain_name}"
}

output "tablero" {
  value = "https://${aws_cloudfront_distribution.api.domain_name}/tablero"
}

output "instancia" {
  description = "Para entrar por SSM: aws ssm start-session --target <instancia>"
  value       = aws_instance.servidor.id
}

output "clave_admin" {
  description = "Clave para cambiar la pregunta o reiniciar equipos (cabecera X-Clave-Admin)."
  value       = random_password.admin.result
  sensitive   = true
}
