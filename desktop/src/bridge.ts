export type HTTPBridge = {
  path: string
  auth_header: string
  auth_prefix: string
  body: string
  result_path: string
  models_path: string
  models_field: string
}
export const defaultBridge: HTTPBridge = {
  path: '/chat/completions',
  auth_header: 'Authorization',
  auth_prefix: 'Bearer ',
  body: JSON.stringify({model:'$model', messages:'$messages', max_tokens:'$max_tokens', stream:false},null,2),
  result_path: 'choices.0.message.content',
  models_path: '/models',
  models_field: 'data.*.id',
}
